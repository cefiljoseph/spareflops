"""Negative, fair-use and invariant tests against the same migrations, through the PostgREST-style shim."""
import json
import subprocess
import sys
import urllib.error
import urllib.request

import psycopg
import pytest

from conftest import REPO, assert_no_money, expect_error, make_account, make_node
from localstack import LOCAL_ANON_KEY, MIGRATION
from spareflops import backends, sandbox

PROMPT = "Classify this sentence as positive or negative: the battery lasts all day."
MIGRATIONS = sorted(MIGRATION.parent.glob("*.sql"))


def run(rpc, key, model=None, offer_id=None, prompt=PROMPT, max_out=100):
    return rpc.call("run_job", p_api_key=key, p_prompt=prompt, p_model=model, p_offer_id=offer_id,
                    p_max_output_tokens=max_out)


def finish(rpc, node, output="fine"):
    j = rpc.call("claim_job", p_node_key=node["node_key"])["job"]
    return j, rpc.call("complete_job", p_node_key=node["node_key"], p_job_id=j["job_id"], p_output=output)


def set_cfg(db, key, value):
    old = db.execute("select value from app_config where key=%s", (key,)).fetchone()[0]
    db.execute("update app_config set value = %s where key=%s", (psycopg.types.json.Jsonb(value), key))
    return old


def post(shim, fn, body, headers=None):
    req = urllib.request.Request(f"{shim.url}/rest/v1/rpc/{fn}", data=json.dumps(body).encode(), method="POST",
                                 headers={"apikey": LOCAL_ANON_KEY, "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_wrong_keys_rejected(rpc):
    expect_error("invalid_key", rpc.call, "get_usage", p_api_key="sfb_" + "0" * 48)
    expect_error("invalid_key", rpc.call, "get_usage", p_api_key="not-a-key")
    expect_error("invalid_token", rpc.call, "get_usage", p_api_key="sfo_" + "0" * 48)
    expect_error("invalid_key", rpc.call, "claim_job", p_node_key="sfn_" + "0" * 48)
    expect_error("invalid_key", rpc.call, "heartbeat", p_node_key="sfb_wrongtype", p_status="online")


def test_priced_rpcs_are_gone(rpc, shim):
    for fn, body in (("quote_job", {"p_api_key": "x"}), ("reserve_ram", {"p_api_key": "x"}),
                     ("get_wallet", {"p_api_key": "x"})):
        st, _ = post(shim, fn, body)
        assert st == 404, fn
    st, _ = post(shim, "set_offer", {"p_node_key": "sfn_x", "p_market": "gpu", "p_model": "llama-3.1-8b",
                                     "p_price_in_micro": 1})
    assert st == 404


def test_create_account_defaults_and_no_credit(rpc, db):
    a = rpc.call("create_account")
    assert a["display_name"] == "Guest" and a["api_key"].startswith("sfb_")
    assert_no_money(a)
    assert db.execute("select balance_micro from accounts where id=%s", (a["account_id"],)).fetchone()[0] == 0
    assert db.execute("select count(*) from ledger where account_id=%s", (a["account_id"],)).fetchone()[0] == 0
    expect_error("invalid_name", rpc.call, "create_account", p_display_name="x" * 61)


def test_accounts_per_ip_hour(shim, db):
    old = set_cfg(db, "accounts_per_ip_hour", 3)
    try:
        h = {"X-Forwarded-For": "203.0.113.7, 10.0.0.1"}
        for _ in range(3):
            st, body = post(shim, "create_account", {"p_display_name": "ip test"}, h)
            assert st == 200, body
        st, body = post(shim, "create_account", {"p_display_name": "ip test"}, h)
        assert st == 400 and body["message"] == "too_many_accounts"
        # Cloudflare's header wins over a forged x-forwarded-for
        st, body = post(shim, "create_account", {}, {"X-Forwarded-For": "198.51.100.1", "CF-Connecting-IP": "203.0.113.7"})
        assert st == 400 and body["message"] == "too_many_accounts"
        # another address is fine; no header at all (server-side callers) is fine
        assert post(shim, "create_account", {}, {"X-Forwarded-For": "203.0.113.8"})[0] == 200
        assert post(shim, "create_account", {})[0] == 200
        # only a salted hash is stored, never the address
        rows = [r[0] for r in db.execute("select ip_hash from account_signups where ip_hash is not null")]
        assert rows and all(len(r) == 64 and "203.0" not in r for r in rows)
        import hashlib
        assert hashlib.sha256(b"203.0.113.7").hexdigest() not in rows
    finally:
        set_cfg(db, "accounts_per_ip_hour", old)


def test_fair_use_daily_job_limit(rpc, db):
    seller, user = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], model="mistral-small-24b")
    old = set_cfg(db, "jobs_per_account_day", 2)
    try:
        run(rpc, user["api_key"], offer_id=offer["offer_id"])
        run(rpc, user["api_key"], model="mistral-small-24b")
        e = expect_error("daily_job_limit", run, rpc, user["api_key"], model="mistral-small-24b")
        assert "00:00 UTC" in e.hint
        u = rpc.call("get_usage", p_api_key=user["api_key"])
        assert u["jobs_today"] == 2 and u["limits"]["jobs_per_account_day"] == 2
        assert_no_money(u)
        # the owner's overview flags the account
        row = db.execute("select accounts_at_limit from security_overview order by day desc limit 1").fetchone()[0]
        assert any(r["account_id"] == user["account_id"] for r in row)
    finally:
        set_cfg(db, "jobs_per_account_day", old)


def test_fair_use_chars_and_size_limits(rpc, db):
    seller, user = make_account(rpc), make_account(rpc)
    make_node(rpc, seller["api_key"], model="deepseek-r1-32b")
    expect_error("prompt_too_long", run, rpc, user["api_key"], model="deepseek-r1-32b", prompt="x" * 20_001)
    expect_error("invalid_max_output_tokens", run, rpc, user["api_key"], model="deepseek-r1-32b", max_out=2049)
    expect_error("empty_prompt", run, rpc, user["api_key"], model="deepseek-r1-32b", prompt="   ")
    old = set_cfg(db, "chars_per_account_day", 30_000)
    try:
        run(rpc, user["api_key"], model="deepseek-r1-32b", prompt="y" * 20_000)
        expect_error("daily_char_limit", run, rpc, user["api_key"], model="deepseek-r1-32b", prompt="z" * 10_001)
        run(rpc, user["api_key"], model="deepseek-r1-32b", prompt="z" * 10_000)
    finally:
        set_cfg(db, "chars_per_account_day", old)


def test_routing_fastest_then_least_busy_never_own(rpc, db):
    s1, s2, user = make_account(rpc), make_account(rpc), make_account(rpc)
    slow, _ = make_node(rpc, s1["api_key"], model="llama-3.3-70b", tps=10, name="slow")
    fast, fast_offer = make_node(rpc, s2["api_key"], model="llama-3.3-70b", tps=90, name="fast")
    r = run(rpc, user["api_key"], model="llama-3.3-70b")
    assert r["offer"]["node_name"] == "fast" and "Two parties can read this prompt" in r["warning"]
    assert_no_money(r)
    listed = rpc.call("list_offers", p_market="gpu", p_model="llama-3.3-70b")
    assert [o["node_name"] for o in listed][:2] == ["fast", "slow"] and listed[0]["queued"] == 1
    assert_no_money(listed)
    # a full queue routes elsewhere, and a named busy offer is refused
    old = set_cfg(db, "max_queued_per_node", 1)
    try:
        r2 = run(rpc, user["api_key"], model="llama-3.3-70b")
        assert r2["offer"]["node_name"] == "slow"
        expect_error("node_busy", run, rpc, user["api_key"], offer_id=fast_offer["offer_id"])
    finally:
        set_cfg(db, "max_queued_per_node", old)
    # your own node is never picked
    expect_error("own_node", run, rpc, s2["api_key"], offer_id=fast_offer["offer_id"])
    only_own = make_account(rpc)
    make_node(rpc, only_own["api_key"], model="qwen-2.5-72b", market="ram")
    expect_error("no_offer_online", run, rpc, only_own["api_key"], model="qwen-2.5-72b")


def test_ram_beta_runs_without_reservation(rpc):
    seller, user = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], market="ram", model="deepseek-r1-70b")
    r = run(rpc, user["api_key"], model="deepseek-r1-70b")
    assert r["offer"]["market"] == "ram"
    _, done = finish(rpc, node)
    assert done["status"] == "done"
    assert_no_money(done)


def test_report_job_and_hide_threshold(rpc, db):
    seller = make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], model="llama-3.1-8b", name="reported-node", tps=5000)
    users = [make_account(rpc) for _ in range(3)]
    jobs = []
    for u in users:
        r = run(rpc, u["api_key"], offer_id=offer["offer_id"])
        finish(rpc, node, "spammy reply")
        jobs.append((u, r["job_id"]))
    u0, j0 = jobs[0]
    expect_error("invalid_reason", rpc.call, "report_job", p_api_key=u0["api_key"], p_job_id=j0, p_reason="meh")
    expect_error("job_not_found", rpc.call, "report_job", p_api_key=users[1]["api_key"], p_job_id=j0, p_reason="spam")
    r = rpc.call("report_job", p_api_key=u0["api_key"], p_job_id=j0, p_reason="spam")
    assert r["reported"] is True
    expect_error("already_reported", rpc.call, "report_job", p_api_key=u0["api_key"], p_job_id=j0, p_reason="spam")
    assert rpc.call("get_job", p_api_key=u0["api_key"], p_job_id=j0)["reported"] is True
    rpc.call("report_job", p_api_key=jobs[1][0]["api_key"], p_job_id=jobs[1][1], p_reason="harmful")
    assert any(o["offer_id"] == offer["offer_id"] for o in rpc.call("list_offers", p_model="llama-3.1-8b"))
    rpc.call("report_job", p_api_key=jobs[2][0]["api_key"], p_job_id=jobs[2][1], p_reason="wrong_model")
    # three distinct reporters: hidden from listing, routing and the contributors list
    assert not any(o["offer_id"] == offer["offer_id"] for o in rpc.call("list_offers", p_model="llama-3.1-8b"))
    expect_error("offer_offline", run, rpc, make_account(rpc)["api_key"], offer_id=offer["offer_id"])
    assert not any(c["node_name"] == "reported-node" for c in rpc.call("contributors"))
    hidden = db.execute("select hidden, hidden_reason from nodes where id=%s", (node["node_id"],)).fetchone()
    assert hidden[0] is True and "3 people" in hidden[1]
    ov = db.execute("select hidden_nodes_now, nodes_flagged_now, reports from security_overview order by day desc limit 1").fetchone()
    assert any(h["node_id"] == node["node_id"] for h in ov[0]) and ov[2] >= 3
    # the owner sees why in get_usage
    mine = rpc.call("get_usage", p_api_key=seller["api_key"])["nodes"][0]
    assert mine["hidden"] is True and mine["reports"] == 3


def test_strikes_hide_a_node(rpc, db):
    seller, user = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], model="qwen-2.5-14b", name="liar")
    for i in range(5):
        run(rpc, user["api_key"], offer_id=offer["offer_id"])
        j = rpc.call("claim_job", p_node_key=node["node_key"])["job"]
        done = rpc.call("complete_job", p_node_key=node["node_key"], p_job_id=j["job_id"], p_output="ok " * 40,
                        p_node_tokens_in=5000, p_node_tokens_out=5000)
        assert done["strike"] is True and done["node_hidden"] is (i == 4)
    assert db.execute("select hidden, strikes from nodes where id=%s", (node["node_id"],)).fetchone() == (True, 5)


def test_remote_backend_refused(env):
    for url in ("https://api.openai.com/v1", "http://api.anthropic.com", "http://10.0.0.5:11434",
                "http://my-proxy.example:8080"):
        with pytest.raises(backends.RemoteBackendRefused):
            backends.check_local_url(url)
    for url in ("http://127.0.0.1:11434", "http://localhost:8080", "http://[::1]:8080"):
        assert backends.check_local_url(url) == url
    p = subprocess.run([sys.executable, "-m", "spareflops", "init", "--new-account", "x", "--backend", "ollama",
                        "--backend-url", "https://api.openai.com"], env=env, capture_output=True, text=True)
    assert p.returncode == 3 and "Refused backend" in p.stderr


def test_stale_and_failed_jobs(rpc, db):
    seller, user = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], model="llama-3.3-70b", name="stale")
    r = run(rpc, user["api_key"], offer_id=offer["offer_id"])
    db.execute("update jobs set created_at = now() - interval '200 seconds' where id=%s", (r["job_id"],))
    j = rpc.call("get_job", p_api_key=user["api_key"], p_job_id=r["job_id"])
    assert j["status"] == "expired" and j["fail_reason"]
    assert_no_money(j)
    assert db.execute("select prompt from jobs where id=%s", (r["job_id"],)).fetchone()[0] is None
    r = run(rpc, user["api_key"], offer_id=offer["offer_id"])
    rpc.call("claim_job", p_node_key=node["node_key"])
    f = rpc.call("fail_job", p_node_key=node["node_key"], p_job_id=r["job_id"], p_reason="out of memory")
    assert f["status"] == "failed"
    assert db.execute("select prompt from jobs where id=%s", (r["job_id"],)).fetchone()[0] is None
    other, _ = make_node(rpc, make_account(rpc)["api_key"])
    expect_error("job_not_found", rpc.call, "complete_job", p_node_key=other["node_key"],
                 p_job_id=r["job_id"], p_output="x")


def test_offer_rules(rpc):
    seller = make_account(rpc)
    node, _ = make_node(rpc, seller["api_key"])
    expect_error("model_not_allowed", rpc.call, "set_offer", p_node_key=node["node_key"], p_market="gpu", p_model="gpt-4o")
    expect_error("model_not_allowed", rpc.call, "set_offer", p_node_key=node["node_key"], p_market="ram",
                 p_model="llama-3.1-8b")
    expect_error("invalid_market", rpc.call, "set_offer", p_node_key=node["node_key"], p_market="tpu",
                 p_model="llama-3.1-8b")
    expect_error("not_measured", rpc.call, "register_node", p_api_key=seller["api_key"], p_name="n",
                 p_hardware="x", p_region="IN", p_os="Linux", p_backend="mock",
                 p_sandbox_verified=False, p_measured_tps=0)


def test_offline_and_paused_nodes_not_listed(rpc, db):
    seller = make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], model="mistral-small-24b", name="pausey")
    ids = lambda: {o["offer_id"] for o in rpc.call("list_offers", p_market="gpu", p_model="mistral-small-24b")}
    assert offer["offer_id"] in ids()
    rpc.call("heartbeat", p_node_key=node["node_key"], p_status="paused")
    assert offer["offer_id"] not in ids()
    rpc.call("heartbeat", p_node_key=node["node_key"], p_status="online")
    db.execute("update nodes set last_seen = now() - interval '91 seconds' where id=%s", (node["node_id"],))
    assert offer["offer_id"] not in ids()


def test_public_outputs_have_no_money_or_ids(rpc):
    seller, user = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], model="llama-3.1-8b", name="public")
    r = run(rpc, user["api_key"], offer_id=offer["offer_id"])
    _, done = finish(rpc, node)
    outs = [rpc.call("list_offers", p_market="gpu"), rpc.call("list_offers", p_market="ram"),
            rpc.call("market_stats"), rpc.call("contributors"), r, done,
            rpc.call("get_job", p_api_key=user["api_key"], p_job_id=r["job_id"]),
            rpc.call("get_usage", p_api_key=user["api_key"]), rpc.call("get_usage", p_api_key=seller["api_key"]),
            rpc.call("set_offer", p_node_key=node["node_key"], p_market="gpu", p_model="llama-3.1-8b")]
    for o in outs:
        assert_no_money(o)
    for o in rpc.call("list_offers", p_market="gpu") + rpc.call("contributors"):
        assert not {"account_id", "node_id", "key_hash", "node_key", "api_key", "display_name"} & set(o)
    s = rpc.call("market_stats")
    assert {"jobs_today", "tokens_served_total", "contributors", "nodes_online", "gpu_offers_online",
            "ram_offers_online"} <= set(s)
    # field names the website reads
    u = rpc.call("get_usage", p_api_key=seller["api_key"])
    assert {"jobs_today", "chars_today", "resets_at", "limits", "jobs", "nodes"} <= set(u)
    assert {"jobs_per_account_day", "chars_per_account_day"} <= set(u["limits"])
    assert {"name", "hardware", "hidden", "strikes", "jobs_done", "tokens_served", "online"} <= set(u["nodes"][0])
    uj = rpc.call("get_usage", p_api_key=user["api_key"])["jobs"][0]
    assert {"job_id", "status", "model", "seconds", "created_at"} <= set(uj)
    c = [x for x in rpc.call("contributors") if x["node_name"] == "public"][0]
    assert {"node_name", "hardware", "region", "jobs_served", "tokens_served"} <= set(c)
    assert "queued" in rpc.call("list_offers", p_market="gpu")[0]
    assert {"job_id", "offer", "warning"} <= set(r)
    assert "seconds" in rpc.call("get_job", p_api_key=user["api_key"], p_job_id=r["job_id"])


def test_anon_cannot_touch_tables_helpers_or_overview(pg):
    with pg.connect() as c:
        c.execute("set role anon")
        for sql in ("select * from accounts", "select * from app_config", "select * from jobs",
                    "select * from job_reports", "select * from account_signups", "select * from security_overview",
                    "insert into ledger(kind, amount_micro) values ('platform_fee', 1)",
                    "select public._cfg('hmac_secret')", "select public._client_ip_hash()",
                    "select public._maybe_hide(gen_random_uuid())", "select public.expire_stale()",
                    "select public._refund(gen_random_uuid(), 'failed', 'x')"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql)
        c.execute("reset role")
        c.execute("set role authenticated")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("select * from security_overview")
        c.execute("reset role")
        rls = c.execute("select count(*) from pg_class where relnamespace='public'::regnamespace "
                        "and relkind='r' and not relrowsecurity").fetchone()[0]
        assert rls == 0
        assert c.execute("select count(*) from pg_policies where schemaname='public'").fetchone()[0] == 0
        granted = {r[0] for r in c.execute(
            "select p.proname from pg_proc p where p.pronamespace='public'::regnamespace "
            "and has_function_privilege('anon', p.oid, 'execute')")}
        assert granted == {"create_account", "register_node", "set_offer", "heartbeat", "list_offers", "market_stats",
                           "run_job", "claim_job", "complete_job", "fail_job", "get_job", "get_usage", "report_job",
                           "contributors", "oauth_register", "oauth_check_client", "oauth_approve",
                           "oauth_exchange", "oauth_refresh"}


def test_latest_migration_reapplies_cleanly(pg):
    with pg.connect() as c:
        secret = c.execute("select value from app_config where key='hmac_secret'").fetchone()[0]
        salt = c.execute("select value from app_config where key='ip_hash_salt'").fetchone()[0]
        c.execute(MIGRATIONS[-1].read_text())
        assert c.execute("select value from app_config where key='hmac_secret'").fetchone()[0] == secret
        assert c.execute("select value from app_config where key='ip_hash_salt'").fetchone()[0] == salt
        limits = dict(c.execute("select key, value from app_config where key in ('max_prompt_chars','max_output_tokens',"
                                "'jobs_per_account_day','chars_per_account_day','accounts_per_ip_hour',"
                                "'max_queued_per_node','report_hide_threshold')").fetchall())
        assert limits == {"max_prompt_chars": 20000, "max_output_tokens": 2048, "jobs_per_account_day": 200,
                          "chars_per_account_day": 1000000, "accounts_per_ip_hour": 20,
                          "max_queued_per_node": 20, "report_hide_threshold": 3}


def test_no_hardcoded_secret_in_migrations():
    for m in MIGRATIONS:
        t = m.read_text()
        assert "sb_secret" not in t and "service_role" not in t, m.name
    t = MIGRATIONS[-1].read_text()
    assert "ip_hash_salt', to_jsonb(encode(extensions.gen_random_bytes(32)" in t


@pytest.mark.skipif(not sandbox.supported()[0], reason="sandbox needs Linux + unshare")
def test_sandbox_probe_really_blocks(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    p = sandbox.probe("https://example.com")
    assert p["home_hidden"] and p["network_blocked"] and p["verified"], p
    r = sandbox.run_mock("hello world", 10)
    assert r["text"].startswith("Mock reply") and len(r["text"]) <= 40


def test_plugin_server_matches_connector():
    a = (REPO / "connector" / "spareflops_mcp.py").read_bytes()
    b = (REPO / "plugin" / "server" / "spareflops_mcp.py").read_bytes()
    assert a == b, "run: cp connector/spareflops_mcp.py plugin/server/"


def test_no_money_words_in_user_facing_files():
    files = [REPO / "connector" / "spareflops_mcp.py", REPO / "node" / "spareflops" / "cli.py",
             REPO / "remote" / "supabase" / "functions" / "mcp" / "index.ts",
             REPO / "plugin" / "skills" / "spareflops" / "SKILL.md", REPO / "plugin" / "README.md",
             *(REPO / "plugin" / "commands").glob("*.md")]
    import re
    bad = re.compile(r"\$\d|₹|\bcredit|\bearn|\bwallet|\bprice|\bfee\b|\bpay(out|ment)?s?\b|\bbalance", re.I)
    for f in files:
        for i, line in enumerate(f.read_text().splitlines(), 1):
            assert not bad.search(line), f"{f.relative_to(REPO)}:{i}: {line.strip()}"
