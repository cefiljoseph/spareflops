"""End-to-end: seller CLI node + buyer MCP connector, against the real migration."""
import asyncio
import hmac
import hashlib
import json
import math
import subprocess
import sys
import time

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from conftest import REPO, make_account

CONNECTOR = REPO / "connector" / "spareflops_mcp.py"
PROMPT = ("Summarise this support ticket in one line: the customer's March invoice shows two "
          "charges for the same plan and they would like one refunded. SECRET-MARKER-7731")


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


def test_end_to_end(rpc, db, env):
    buyer = make_account(rpc, "buyer")
    seller = make_account(rpc, "seller")
    assert buyer["test_grant_micro"] == 5_000_000

    # Seller: install flow through the real CLI.
    out = cli(env, "init", "--key", seller["api_key"], "--name", "rig-in-pune", "--region", "IN").stdout
    assert "Linked" in out
    out = cli(env, "check").stdout
    assert "Registered node" in out, out
    out = cli(env, "offer", "--model", "llama-3.1-8b", "--in", "0.20", "--out", "0.60").stdout
    assert "You keep 90%" in out
    daemon = subprocess.Popen([sys.executable, "-m", "spareflops", "start", "--poll", "0.3", "--max-jobs", "1"],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        # wait for the heartbeat to make the offer visible
        for _ in range(50):
            if rpc.call("list_offers", p_market="gpu", p_model="llama-3.1-8b"):
                break
            time.sleep(0.2)

        benv = dict(env, SPAREFLOPS_API_KEY=buyer["api_key"])

        async def steps(s):
            tools = {t.name for t in (await s.list_tools()).tools}
            assert tools == {"find_offers", "quote_job", "run_job", "get_job", "get_wallet"}
            offers = tool_json(await s.call_tool("find_offers", {"model": "llama-3.1-8b"}))
            quote = tool_json(await s.call_tool("quote_job", {"prompt": PROMPT, "model": "llama-3.1-8b",
                                                              "max_output_tokens": 200}))
            job = tool_json(await s.call_tool("run_job", {
                "prompt": PROMPT, "offer_id": quote["offer"]["offer_id"],
                "max_cost_usd": quote["max_cost_usd"], "max_output_tokens": 200, "wait_seconds": 60}))
            wallet = tool_json(await s.call_tool("get_wallet", {}))
            return offers, quote, job, wallet

        offers, quote, job, wallet = asyncio.run(drive_connector(benv, steps))
        daemon.wait(timeout=60)
    finally:
        if daemon.poll() is None:
            daemon.kill()
    log_out = daemon.stdout.read()

    # find_offers saw the node, with honest labels
    assert offers["count"] >= 1
    mine = [o for o in offers["offers"] if o["offer_id"] == quote["offer"]["offer_id"]][0]
    assert mine["mock"] is True and "echo" in mine["note"]
    # quote carries the warning and the minimum charge
    assert "Two parties can read this prompt" in quote["warning"]
    assert quote["minimum_charge"] == "$0.001000"
    est_in = math.ceil(len(PROMPT) / 4)
    assert quote["estimated_input_tokens"] == est_in

    # job finished with a mock reply and attribution
    assert job["status"] == "done", (job, log_out)
    assert job["output"].startswith("Mock reply")
    assert "via SpareFlops" in job["attribution"]

    with db.cursor() as c:
        j = c.execute("select id, buyer_id, seller_id, cost_micro, seller_micro, fee_micro, prompt, output, "
                      "est_tokens_in, est_tokens_out, receipt, receipt_sig, hold_micro from jobs where id=%s",
                      (job["job_id"],)).fetchone()
        jid, buyer_id, seller_id, cost, s_micro, fee, prompt, output, tin, tout, receipt, sig, hold = j
        # metering: coordinator's own estimate, chars/4
        assert tin == est_in and tout == math.ceil(len(output) / 4)
        metered = math.ceil((tin * 200_000 + tout * 600_000) / 1_000_000)
        assert cost == max(metered, 1000)
        assert cost <= hold
        # 90 / 10 split, exact
        assert s_micro == cost * 9000 // 10000 and fee == cost - s_micro
        # ledger sums to zero for the job
        rows = c.execute("select kind, account_id, amount_micro from ledger where job_id=%s", (jid,)).fetchall()
        assert sum(r[2] for r in rows) == 0
        kinds = {r[0]: r for r in rows}
        assert kinds["buyer_debit"][1] == buyer_id and kinds["buyer_debit"][2] == -cost
        assert kinds["seller_credit"][1] == seller_id and kinds["seller_credit"][2] == s_micro
        assert kinds["platform_fee"][1] is None and kinds["platform_fee"][2] == fee
        # balances: buyer charged 100%, seller pending +90%
        b = c.execute("select balance_micro, held_micro from accounts where id=%s", (buyer_id,)).fetchone()
        assert b == (5_000_000 - cost, 0)
        s = c.execute("select balance_micro, pending_micro from accounts where id=%s", (seller_id,)).fetchone()
        assert s == (5_000_000, s_micro)
        # prompt deleted at settlement
        assert prompt is None
        assert c.execute("select count(*) from jobs where prompt like '%%SECRET-MARKER-7731%%'").fetchone()[0] == 0
        # receipt HMAC verifies with the platform secret, and tampering breaks it
        secret = c.execute("select value #>> '{}' from app_config where key='hmac_secret'").fetchone()[0]
        good = hmac.new(secret.encode(), receipt.encode(), hashlib.sha256).hexdigest()
        assert hmac.compare_digest(good, sig)
        r = json.loads(receipt)
        assert r["cost_micro"] == cost and r["seller_micro"] == s_micro and r["fee_micro"] == fee
        tampered = receipt.replace(f'"cost_micro": {cost}', f'"cost_micro": {cost - 1}')
        assert hmac.new(secret.encode(), tampered.encode(), hashlib.sha256).hexdigest() != sig

    # wallet tool and CLI earnings agree with the ledger
    assert wallet["test_credit"] is True
    earn = cli(env, "earnings").stdout
    assert job["job_id"][:8] in earn
    # node log never contains prompt text
    logs = cli(env, "logs").stdout
    assert "job_done" in logs and "SECRET-MARKER" not in logs and "Mock reply" not in logs


def test_connector_rules_and_missing_key(env):
    e = dict(env)
    e.pop("SPAREFLOPS_API_KEY", None)

    async def steps(s):
        init_tools = {t.name: t.description for t in (await s.list_tools()).tools}
        res = await s.call_tool("get_wallet", {})
        return init_tools, res

    tools, res = asyncio.run(drive_connector(e, steps))
    assert "after quote_job" in tools["run_job"] and "never send" in tools["run_job"].lower()
    assert "passwords" in tools["run_job"]
    assert res.is_error and "SPAREFLOPS_API_KEY" in res.content[0].text
