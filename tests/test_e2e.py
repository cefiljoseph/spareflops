"""End-to-end: a volunteer's node (real CLI quickstart) + Claude's stdio connector, against the real migrations."""
import asyncio
import hashlib
import hmac
import json
import math
import subprocess
import sys
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from conftest import REPO, assert_no_money, make_account

CONNECTOR = REPO / "connector" / "spareflops_mcp.py"
PROMPT = ("Summarise this support ticket in one line: the customer's March invoice shows two "
          "charges for the same plan and they would like one reversed. SECRET-MARKER-7731")


def cli(env, *args, check=True):
    p = subprocess.run([sys.executable, "-m", "spareflops", *args], env=env,
                       capture_output=True, text=True, timeout=120)
    if check and p.returncode != 0:
        raise AssertionError(f"spareflops {' '.join(args)} failed:\n{p.stdout}\n{p.stderr}")
    return p


def tool_json(result):
    assert not result.is_error, result.content
    if getattr(result, "structured_content", None):
        sc = result.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(result.content[0].text)


async def drive_connector(env, steps):
    params = StdioServerParameters(command=sys.executable, args=[str(CONNECTOR)], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            return await steps(s)


def wait_for_offer(rpc, model, tries=100):
    for _ in range(tries):
        if rpc.call("list_offers", p_market="gpu", p_model=model):
            return True
        time.sleep(0.2)
    return False


def test_end_to_end_quickstart_and_connector(rpc, db, env, tmp_path):
    # Volunteer: ONE command on a fresh machine. It creates an account, checks, registers, offers, serves.
    daemon = subprocess.Popen([sys.executable, "-m", "spareflops", "start", "--model", "qwen-2.5-14b",
                               "--name", "rig-in-pune", "--region", "IN", "--poll", "0.3", "--max-jobs", "1"],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    # Claude user: no key anywhere. The connector creates an account on first use and saves it.
    claude_home = tmp_path / "claude-home"
    benv = dict(env, SPAREFLOPS_HOME=str(claude_home / ".spareflops"), HOME=str(claude_home))
    benv.pop("SPAREFLOPS_API_KEY", None)
    try:
        assert wait_for_offer(rpc, "qwen-2.5-14b"), daemon.stdout.read() if daemon.poll() is not None else "no offer"

        async def steps(s):
            tools = {t.name for t in (await s.list_tools()).tools}
            assert tools == {"find_offers", "run_job", "get_job", "get_usage", "report_job"}
            offers = tool_json(await s.call_tool("find_offers", {"model": "qwen-2.5-14b"}))
            job = tool_json(await s.call_tool("run_job", {"prompt": PROMPT, "model": "qwen-2.5-14b",
                                                          "max_output_tokens": 200, "wait_seconds": 60}))
            usage = tool_json(await s.call_tool("get_usage", {}))
            again = tool_json(await s.call_tool("get_job", {"job_id": job["job_id"]}))
            return offers, job, usage, again

        offers, job, usage, again = asyncio.run(drive_connector(benv, steps))
        daemon.wait(timeout=60)
    finally:
        if daemon.poll() is None:
            daemon.kill()
    log_out = daemon.stdout.read()

    # quickstart printed its steps
    for step in ("[1/3] Creating a contributor account", "[2/3] Checking the sandbox", "[3/3] Publishing your offer",
                 "Online as 'rig-in-pune'", "served in"):
        assert step in log_out, log_out
    volunteer_cfg = json.loads((Path(env["SPAREFLOPS_HOME"]) / "config.json").read_text())
    assert volunteer_cfg["api_key"].startswith("sfb_") and volunteer_cfg["node_key"].startswith("sfn_")

    # connector created and saved its own account (0600)
    cfg_path = claude_home / ".spareflops" / "config.json"
    saved = json.loads(cfg_path.read_text())
    assert saved["api_key"].startswith("sfb_") and saved["api_key"] != volunteer_cfg["api_key"]
    assert oct(cfg_path.stat().st_mode & 0o777) == "0o600"

    mine = [o for o in offers["offers"] if o["node_name"] == "rig-in-pune"][0]
    assert mine["mock"] is True and "echo" in mine["note"] and mine["queued"] == 0
    assert job["status"] == "done", (job, log_out)
    assert job["output"].startswith("Mock reply")
    assert "via SpareFlops" in job["attribution"] and "volunteer" in job["attribution"]
    assert "Two parties can read this prompt" in job["warning"]
    assert isinstance(job["seconds"], (int, float)) and job["seconds"] >= 0
    assert usage["jobs_today"] == 1 and usage["limits"]["jobs_per_account_day"] == 200
    assert usage["chars_today"] == len(PROMPT)
    for payload in (offers, job, usage, again):
        assert_no_money(payload)

    with db.cursor() as c:
        row = c.execute("select prompt, output, est_tokens_in, est_tokens_out, receipt, receipt_sig, seller_id, buyer_id "
                        "from jobs where id=%s", (job["job_id"],)).fetchone()
        prompt, output, tin, tout, receipt, sig, seller_id, buyer_id = row
        assert tin == math.ceil(len(PROMPT) / 4) and tout == math.ceil(len(output) / 4)
        assert prompt is None  # deleted once finished
        assert c.execute("select count(*) from jobs where prompt like '%%SECRET-MARKER-7731%%'").fetchone()[0] == 0
        secret = c.execute("select value #>> '{}' from app_config where key='hmac_secret'").fetchone()[0]
        assert hmac.compare_digest(hmac.new(secret.encode(), receipt.encode(), hashlib.sha256).hexdigest(), sig)
        assert_no_money(json.loads(receipt))
        # no money moved anywhere
        assert c.execute("select count(*) from ledger where job_id=%s", (job["job_id"],)).fetchone()[0] == 0
        assert c.execute("select balance_micro, held_micro, pending_micro from accounts where id in (%s, %s)",
                         (seller_id, buyer_id)).fetchall() == [(0, 0, 0), (0, 0, 0)]

    stats = cli(env, "stats").stdout
    assert job["job_id"][:8] in stats and "Served in total: 1 jobs" in stats
    status = cli(env, "status").stdout
    assert "Served     1 jobs" in status
    logs = cli(env, "logs").stdout
    assert "job_done" in logs and "SECRET-MARKER" not in logs and "Mock reply" not in logs
    # second start on a configured machine does no setup
    p2 = subprocess.Popen([sys.executable, "-m", "spareflops", "start", "--poll", "0.2"], env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    first = p2.stdout.readline()
    p2.terminate()
    rest = p2.communicate(timeout=30)[0]
    assert first.startswith("Online as") and "Setting up" not in first + rest, first + rest
    assert "Paused" in rest

    # contributors list and public stats show the work
    contrib = rpc.call("contributors")
    assert any(c["node_name"] == "rig-in-pune" and c["jobs_served"] >= 1 for c in contrib)
    stats_pub = rpc.call("market_stats")
    assert stats_pub["tokens_served_total"] >= tin + tout and stats_pub["contributors"] >= 1
    assert_no_money(contrib)
    assert_no_money(stats_pub)
    for text in (log_out, stats, status):
        low = text.lower()
        assert "$" not in text and "earn" not in low and "credit" not in low and "price" not in low


def test_connector_rules_and_existing_key(rpc, env):
    acct = make_account(rpc, "has key")
    e = dict(env, SPAREFLOPS_API_KEY=acct["api_key"])

    async def steps(s):
        init_tools = {t.name: t.description for t in (await s.list_tools()).tools}
        res = await s.call_tool("get_usage", {})
        bad = await s.call_tool("report_job", {"job_id": "00000000-0000-0000-0000-000000000000", "reason": "spam"})
        return init_tools, res, bad

    tools, res, bad = asyncio.run(drive_connector(e, steps))
    assert "never send passwords" in tools["run_job"] and "Free" in tools["run_job"]
    assert tool_json(res)["jobs_today"] == 0
    assert bad.is_error and "job_not_found" in bad.content[0].text
    # an explicit key is used, nothing is written to disk
    assert not (Path(env["SPAREFLOPS_HOME"]) / "config.json").exists()


def test_connector_unreachable_is_a_clear_error(env):
    e = dict(env, SPAREFLOPS_URL="http://127.0.0.1:9")
    e.pop("SPAREFLOPS_API_KEY", None)

    async def steps(s):
        return await s.call_tool("find_offers", {})

    res = asyncio.run(drive_connector(e, steps))
    assert res.is_error and "unreachable" in res.content[0].text
