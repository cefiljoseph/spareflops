"""Negative and invariant tests against the same migration, through the PostgREST-style shim."""
import subprocess
import sys

import psycopg
import pytest

from conftest import REPO, expect_error, make_account, make_node
from localstack import MIGRATION
from spareflops import backends, sandbox

PROMPT = "Classify this sentence as positive or negative: the battery lasts all day."


def run(rpc, key, offer_id, cap=50_000, prompt=PROMPT, max_out=100):
    return rpc.call("run_job", p_api_key=key, p_offer_id=offer_id, p_prompt=prompt,
                    p_max_cost_micro=cap, p_max_output_tokens=max_out)


def test_wrong_keys_rejected(rpc):
    expect_error("invalid_key", rpc.call, "get_wallet", p_api_key="sfb_" + "0" * 48)
    expect_error("invalid_key", rpc.call, "get_wallet", p_api_key="not-a-key")
    expect_error("invalid_key", rpc.call, "claim_job", p_node_key="sfn_" + "0" * 48)
    expect_error("invalid_key", rpc.call, "heartbeat", p_node_key="sfb_wrongtype", p_status="online")


def test_low_balance_rejected_and_nothing_held(rpc, db):
    seller, buyer = make_account(rpc), make_account(rpc)
    _, offer = make_node(rpc, seller["api_key"])
    db.execute("update accounts set balance_micro = 2000 where id = %s", (buyer["account_id"],))
    expect_error("insufficient_balance", run, rpc, buyer["api_key"], offer["offer_id"], cap=5000)
    assert db.execute("select balance_micro, held_micro from accounts where id=%s",
                      (buyer["account_id"],)).fetchone() == (2000, 0)
    assert db.execute("select count(*) from jobs where buyer_id=%s", (buyer["account_id"],)).fetchone()[0] == 0


def test_cap_below_minimum_rejected(rpc):
    seller, buyer = make_account(rpc), make_account(rpc)
    _, offer = make_node(rpc, seller["api_key"])
    expect_error("cap_below_minimum", run, rpc, buyer["api_key"], offer["offer_id"], cap=999)


def test_cap_shrinks_output_budget_so_cost_never_exceeds_cap(rpc):
    seller, buyer = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], price_in=10_000_000, price_out=20_000_000)
    r = run(rpc, buyer["api_key"], offer["offer_id"], cap=1500, max_out=4000)
    assert r["max_output_tokens"] < 4000
    j = rpc.call("claim_job", p_node_key=node["node_key"])["job"]
    done = rpc.call("complete_job", p_node_key=node["node_key"], p_job_id=j["job_id"], p_output="x" * 100_000)
    assert done["cost_micro"] <= 1500


def test_self_trade_blocked(rpc):
    seller = make_account(rpc)
    _, offer = make_node(rpc, seller["api_key"], model="qwen-2.5-14b")
    expect_error("self_trade_blocked", run, rpc, seller["api_key"], offer["offer_id"])
    expect_error("self_trade_blocked", rpc.call, "quote_job", p_api_key=seller["api_key"],
                 p_offer_id=offer["offer_id"], p_prompt_chars=10, p_max_output_tokens=10)
    # auto-routing never picks your own node (it is the only qwen-2.5-14b node in this DB)
    expect_error("no_offer_online", rpc.call, "quote_job", p_api_key=seller["api_key"],
                 p_model="qwen-2.5-14b", p_prompt_chars=10, p_max_output_tokens=10)


def test_auto_route_picks_cheapest_online(rpc):
    s1, s2, buyer = make_account(rpc), make_account(rpc), make_account(rpc)
    _, cheap = make_node(rpc, s1["api_key"], model="deepseek-r1-32b", price_out=300_000)
    _, dear = make_node(rpc, s2["api_key"], model="deepseek-r1-32b", price_out=900_000)
    q = rpc.call("quote_job", p_api_key=buyer["api_key"], p_model="deepseek-r1-32b",
                 p_prompt_chars=400, p_max_output_tokens=100)
    assert q["offer"]["offer_id"] == cheap["offer_id"]
    assert "Two parties can read this prompt" in q["warning"]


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


def test_stale_job_refunded(rpc, db):
    seller, buyer = make_account(rpc), make_account(rpc)
    _, offer = make_node(rpc, seller["api_key"])
    r = run(rpc, buyer["api_key"], offer["offer_id"], cap=20_000)
    assert db.execute("select balance_micro, held_micro from accounts where id=%s",
                      (buyer["account_id"],)).fetchone() == (5_000_000 - 20_000, 20_000)
    db.execute("update jobs set created_at = now() - interval '200 seconds' where id=%s", (r["job_id"],))
    j = rpc.call("get_job", p_api_key=buyer["api_key"], p_job_id=r["job_id"])
    assert j["status"] == "expired" and j["refunded_micro"] == 20_000 and j["cost_micro"] is None
    assert db.execute("select balance_micro, held_micro from accounts where id=%s",
                      (buyer["account_id"],)).fetchone() == (5_000_000, 0)
    assert db.execute("select prompt from jobs where id=%s", (r["job_id"],)).fetchone()[0] is None


def test_failed_job_refunded(rpc, db):
    seller, buyer = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"])
    r = run(rpc, buyer["api_key"], offer["offer_id"], cap=20_000)
    rpc.call("claim_job", p_node_key=node["node_key"])
    f = rpc.call("fail_job", p_node_key=node["node_key"], p_job_id=r["job_id"], p_reason="out of memory")
    assert f["refunded_micro"] == 20_000
    assert db.execute("select balance_micro, held_micro from accounts where id=%s",
                      (buyer["account_id"],)).fetchone() == (5_000_000, 0)
    # another node can't touch this job
    other, _ = make_node(rpc, make_account(rpc)["api_key"])
    expect_error("job_not_found", rpc.call, "complete_job", p_node_key=other["node_key"],
                 p_job_id=r["job_id"], p_output="x")


def test_test_grant_only_once_and_global_cap(rpc, db):
    a = make_account(rpc)
    assert db.execute("select count(*), sum(amount_micro) from ledger where kind='test_grant' and account_id=%s",
                      (a["account_id"],)).fetchone() == (1, 5_000_000)
    old = db.execute("select value from app_config where key='test_grant_global_cap_micro'").fetchone()[0]
    given = db.execute("select sum(amount_micro) from ledger where kind='test_grant'").fetchone()[0]
    try:
        db.execute("update app_config set value = to_jsonb(%s::bigint) where key='test_grant_global_cap_micro'",
                   (given,))
        b = make_account(rpc)
        assert b["test_grant_micro"] == 0
        w = rpc.call("get_wallet", p_api_key=b["api_key"])
        assert w["balance_micro"] == 0
    finally:
        db.execute("update app_config set value = %s where key='test_grant_global_cap_micro'",
                   (psycopg.types.json.Jsonb(old),))


def test_offer_rules(rpc):
    seller = make_account(rpc)
    node, _ = make_node(rpc, seller["api_key"])
    expect_error("model_not_allowed", rpc.call, "set_offer", p_node_key=node["node_key"], p_market="gpu",
                 p_model="gpt-4o", p_price_in_micro=100_000, p_price_out_micro=100_000)
    expect_error("price_out_of_band", rpc.call, "set_offer", p_node_key=node["node_key"], p_market="gpu",
                 p_model="llama-3.1-8b", p_price_in_micro=1, p_price_out_micro=100_000)
    expect_error("not_measured", rpc.call, "register_node", p_api_key=seller["api_key"], p_name="n",
                 p_hardware="x", p_region="IN", p_os="Linux", p_backend="mock",
                 p_sandbox_verified=False, p_measured_tps=0)


def test_offline_and_paused_nodes_not_listed(rpc, db):
    seller = make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], model="mistral-small-24b")
    ids = lambda: {o["offer_id"] for o in rpc.call("list_offers", p_market="gpu", p_model="mistral-small-24b")}
    assert offer["offer_id"] in ids()
    rpc.call("heartbeat", p_node_key=node["node_key"], p_status="paused")
    assert offer["offer_id"] not in ids()
    rpc.call("heartbeat", p_node_key=node["node_key"], p_status="online")
    db.execute("update nodes set last_seen = now() - interval '91 seconds' where id=%s", (node["node_id"],))
    assert offer["offer_id"] not in ids()


def test_inflated_node_count_is_a_strike_not_billed(rpc, db):
    seller, buyer = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"])
    r = run(rpc, buyer["api_key"], offer["offer_id"], cap=50_000)
    j = rpc.call("claim_job", p_node_key=node["node_key"])["job"]
    done = rpc.call("complete_job", p_node_key=node["node_key"], p_job_id=j["job_id"], p_output="ok " * 40,
                    p_node_tokens_in=5000, p_node_tokens_out=5000)
    assert done["strike"] is True and done["cost_micro"] == 1000  # billed on our count: minimum charge
    assert db.execute("select strikes from nodes where id=%s", (node["node_id"],)).fetchone()[0] == 1


def test_ram_reservation(rpc, db):
    seller, buyer = make_account(rpc), make_account(rpc)
    node, offer = make_node(rpc, seller["api_key"], market="ram", model="qwen-2.5-72b", price_hour=400_000)
    expect_error("reserve_first", run, rpc, buyer["api_key"], offer["offer_id"])
    expect_error("invalid_hours", rpc.call, "reserve_ram", p_api_key=buyer["api_key"],
                 p_offer_id=offer["offer_id"], p_hours=0)
    res = rpc.call("reserve_ram", p_api_key=buyer["api_key"], p_offer_id=offer["offer_id"], p_hours=2)
    assert res["cost_micro"] == 800_000
    rows = db.execute("select amount_micro from ledger where reservation_id=%s", (res["reservation_id"],)).fetchall()
    assert sum(r[0] for r in rows) == 0 and len(rows) == 3
    r = run(rpc, buyer["api_key"], offer["offer_id"], cap=0)
    assert r["hold_micro"] == 0
    j = rpc.call("claim_job", p_node_key=node["node_key"])["job"]
    done = rpc.call("complete_job", p_node_key=node["node_key"], p_job_id=j["job_id"], p_output="fine")
    assert done["cost_micro"] == 0
    assert rpc.call("get_wallet", p_api_key=buyer["api_key"])["balance_micro"] == 5_000_000 - 800_000


def test_anon_cannot_touch_tables_or_helpers(pg):
    with pg.connect() as c:
        c.execute("set role anon")
        for sql in ("select * from accounts", "select * from app_config", "select * from jobs",
                    "insert into ledger(kind, amount_micro) values ('platform_fee', 1)",
                    "select public._cfg('hmac_secret')",
                    "select public._refund(gen_random_uuid(), 'failed', 'x')"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql)
        c.execute("reset role")
        rls = c.execute("select count(*) from pg_class where relnamespace='public'::regnamespace "
                        "and relkind='r' and not relrowsecurity").fetchone()[0]
        assert rls == 0
        policies = c.execute("select count(*) from pg_policies where schemaname='public'").fetchone()[0]
        assert policies == 0


def test_list_offers_hides_ids_and_keys(rpc):
    seller = make_account(rpc)
    make_node(rpc, seller["api_key"], model="llama-3.3-70b")
    for o in rpc.call("list_offers", p_market="gpu", p_model="llama-3.3-70b"):
        assert not {"account_id", "node_id", "key_hash", "node_key", "api_key"} & set(o)


def test_migration_reapplies_cleanly(pg):
    with pg.connect() as c:
        secret = c.execute("select value from app_config where key='hmac_secret'").fetchone()[0]
        for m in sorted(MIGRATION.parent.glob("*.sql")):
            c.execute(m.read_text())
        assert c.execute("select value from app_config where key='hmac_secret'").fetchone()[0] == secret


def test_no_hardcoded_secret_in_migration():
    sql = MIGRATION.read_text()
    assert "gen_random_bytes(32)" in sql and "hmac_secret" in sql
    for m in MIGRATION.parent.glob("*.sql"):
        t = m.read_text()
        assert "sb_secret" not in t and "service_role" not in t, m.name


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
