"""The remote (Streamable HTTP) connector, driven by the official MCP client, end to end."""
import asyncio
import socket
import subprocess
import sys
import time
import urllib.request

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from conftest import REPO, make_account, make_node
from test_e2e import tool_json


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(env):
    port = _port()
    p = subprocess.Popen(["node", str(REPO / "tests" / "remote_server.mjs"), str(port)], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
            return p, port
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise AssertionError(p.stdout.read())


async def _session(url, steps):
    async with streamable_http_client(url) as streams:
        r, w = streams[0], streams[1]
        async with ClientSession(r, w) as s:
            init = await s.initialize()
            return init, await steps(s)


def test_remote_connector_end_to_end(rpc, env):
    buyer = make_account(rpc, "remote buyer")
    seller = make_account(rpc, "remote seller")
    n, o = make_node(rpc, seller["api_key"], price_in=200_000, price_out=600_000)
    node_key, offer_id = n["node_key"], o["offer_id"]

    server, port = _start_server(env)
    stop = False

    async def fake_node():
        # Answers one job the way the seller daemon would.
        deadline = time.monotonic() + 30
        while not stop and time.monotonic() < deadline:
            j = rpc.call("claim_job", p_node_key=node_key)["job"]
            if j:
                rpc.call("complete_job", p_node_key=node_key, p_job_id=j["job_id"],
                         p_output="Mock reply: done.", p_node_tokens_in=None, p_node_tokens_out=None)
                return
            await asyncio.sleep(0.2)

    try:
        url = f"http://127.0.0.1:{port}/mcp?key={buyer['api_key']}"

        async def steps(s):
            tools = {t.name: t for t in (await s.list_tools()).tools}
            offers = tool_json(await s.call_tool("find_offers", {"model": "llama-3.1-8b"}))
            quote = tool_json(await s.call_tool("quote_job", {"prompt": "Say hi.", "offer_id": offer_id}))
            node_task = asyncio.create_task(fake_node())
            job = tool_json(await s.call_tool("run_job", {"prompt": "Say hi.", "offer_id": quote["offer"]["offer_id"],
                                                          "max_cost_usd": quote["max_cost_usd"], "wait_seconds": 20}))
            await node_task
            wallet = tool_json(await s.call_tool("get_wallet", {}))
            again = tool_json(await s.call_tool("get_job", {"job_id": job["job_id"]}))
            return tools, offers, quote, job, wallet, again

        init, (tools, offers, quote, job, wallet, again) = asyncio.run(_session(url, steps))
    finally:
        stop = True
        server.kill()

    assert init.server_info.name == "spareflops"
    assert "quote_job first" in init.instructions
    assert set(tools) == {"find_offers", "quote_job", "run_job", "get_job", "get_wallet"}
    assert tools["run_job"].annotations.read_only_hint is False
    assert tools["find_offers"].annotations.read_only_hint is True
    assert offers["count"] >= 1 and any(o["offer_id"] == offer_id for o in offers["offers"])
    assert "Two parties can read this prompt" in quote["warning"]
    assert job["status"] == "done" and job["output"] == "Mock reply: done."
    assert "via SpareFlops" in job["attribution"]
    assert again["status"] == "done"
    assert wallet["test_credit"] is True
    assert wallet["balance"] != "$5.0000"   # something was charged


def test_remote_connector_without_key(rpc, env):
    server, port = _start_server(env)
    try:
        async def steps(s):
            free = tool_json(await s.call_tool("find_offers", {}))
            paid = await s.call_tool("get_wallet", {})
            bad = await s.call_tool("get_wallet", {})
            return free, paid, bad

        _, (free, paid, _) = asyncio.run(_session(f"http://127.0.0.1:{port}/mcp", steps))
    finally:
        server.kill()
    assert "offers" in free
    assert paid.is_error and "No SpareFlops key" in paid.content[0].text


def test_remote_connector_rejects_wrong_key(rpc, env):
    server, port = _start_server(env)
    try:
        async def steps(s):
            return await s.call_tool("get_wallet", {})

        _, res = asyncio.run(_session(f"http://127.0.0.1:{port}/mcp?key=sfb_{'0' * 48}", steps))
    finally:
        server.kill()
    assert res.is_error and "No account has this key" in res.content[0].text
