import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
sys.path.insert(0, str(REPO / "node"))

from localstack import LOCAL_ANON_KEY, LocalPostgres, RpcShim  # noqa: E402
from spareflops.rpc import Client, RpcError  # noqa: E402


@pytest.fixture(scope="session")
def pg():
    p = LocalPostgres().start()
    try:
        p.apply_migration()
        yield p
    finally:
        p.stop()


@pytest.fixture(scope="session")
def shim(pg):
    s = RpcShim(pg).start()
    yield s
    s.stop()


@pytest.fixture(scope="session")
def rpc(shim):
    return Client(url=shim.url, anon_key=LOCAL_ANON_KEY)


@pytest.fixture()
def db(pg):
    with pg.connect() as c:
        yield c


@pytest.fixture()
def env(shim, tmp_path):
    """Environment for subprocesses (CLI, MCP server) pointed at the local stack."""
    home = tmp_path / "home"
    home.mkdir()
    e = dict(os.environ)
    e.update(SPAREFLOPS_URL=shim.url, SPAREFLOPS_ANON_KEY=LOCAL_ANON_KEY,
             SPAREFLOPS_HOME=str(home / ".spareflops"), HOME=str(home),
             PYTHONPATH=str(REPO / "node"))
    return e


def make_account(rpc, name="t"):
    return rpc.call("create_account", p_display_name=name)


def make_node(rpc, api_key, market="gpu", model="llama-3.1-8b", backend="mock", tps=50.0, name="n"):
    n = rpc.call("register_node", p_api_key=api_key, p_name=name, p_hardware="RTX 4090 24GB",
                 p_region="IN", p_os="Linux", p_backend=backend, p_sandbox_verified=True,
                 p_measured_tps=tps)
    o = rpc.call("set_offer", p_node_key=n["node_key"], p_market=market, p_model=model)
    rpc.call("heartbeat", p_node_key=n["node_key"], p_status="online")
    return n, o


def expect_error(code, fn, *a, **k):
    with pytest.raises(RpcError) as ei:
        fn(*a, **k)
    assert ei.value.message == code, f"expected {code}, got {ei.value.message} ({ei.value.hint})"
    return ei.value


MONEY_WORDS = ("micro", "price", "cost", "balance", "fee", "earn", "credit", "wallet", "usd", "inr",
               "pay", "charge", "refund", "hold")


def assert_no_money(obj, path="$"):
    """No key anywhere in an RPC or tool payload may be about money."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            low = k.lower()
            assert not any(w in low for w in MONEY_WORDS), f"money field {path}.{k}"
            assert_no_money(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            assert_no_money(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        assert "$" not in obj and "₹" not in obj, f"currency in {path}: {obj[:80]}"
