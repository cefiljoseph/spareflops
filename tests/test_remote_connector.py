"""The remote (Streamable HTTP) connector with OAuth 2.1, end to end against the local stack.

Covers: the 401 challenge, discovery metadata, dynamic client registration, the approval step
(as the website's connect page performs it), PKCE, token exchange, refresh rotation, and the
official MCP client's own OAuth flow driving the tools.
"""
import asyncio
import base64
import hashlib
import json
import os
import secrets
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata

from conftest import REPO, assert_no_money, make_account, make_node
from test_e2e import tool_json

REDIRECT = "https://claude.example/api/mcp/auth_callback"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def http(method, url, body=None, headers=None, form=False):
    data = None
    h = dict(headers or {})
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        r = _opener.open(req, timeout=10)
        status, hdrs, raw = r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        status, hdrs, raw = e.code, e.headers, e.read()
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = raw.decode()
    return status, hdrs, parsed


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(env):
    port = _port()
    e = dict(env, SPAREFLOPS_CONNECT_PAGE="https://site.example/connect.html")
    p = subprocess.Popen(["node", str(REPO / "tests" / "remote_server.mjs"), str(port)], env=e,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/mcp", timeout=1)
            return p, f"http://127.0.0.1:{port}/mcp"
        except OSError:
            time.sleep(0.1)
    p.kill()
    raise AssertionError(p.stdout.read())


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _approve_via_page(base, auth_url, api_key, deny=False):
    """Follow /authorize to the connect page and approve as the page would. Returns the final redirect."""
    st, hdrs, _ = http("GET", auth_url)
    assert st == 302, st
    page = urllib.parse.urlparse(hdrs["Location"])
    assert page.netloc == "site.example", hdrs["Location"]
    q = dict(urllib.parse.parse_qsl(page.query))
    assert q["approve"] == f"{base}/authorize/approve"
    st, _, body = http("POST", q["approve"], {"key": api_key, "deny": deny, "client_id": q["client_id"],
                                              "redirect_uri": q["redirect_uri"], "code_challenge": q["code_challenge"],
                                              "state": q.get("state", "")})
    assert st == 200, body
    return body["redirect"], q


def _manual_tokens(base, api_key):
    st, _, client = http("POST", f"{base}/register", {"redirect_uris": [REDIRECT], "client_name": "Claude"})
    assert st == 201, client
    verifier, challenge = _pkce()
    auth_url = f"{base}/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECT,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "xyz", "scope": "spareflops"})
    redirect, q = _approve_via_page(base, auth_url, api_key)
    assert q["client_name"] == "Claude"
    back = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(redirect).query))
    assert back["state"] == "xyz" and back["code"].startswith("sfa_")
    return client, verifier, back["code"]


def _mcp(base, token, method, params=None, id_=1):
    return http("POST", base, {"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}},
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"})


def test_discovery_and_challenge(env):
    server, base = _start_server(env)
    try:
        st, hdrs, body = http("POST", base, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert st == 401
        assert f'resource_metadata="{base}/.well-known/oauth-protected-resource"' in hdrs["WWW-Authenticate"]
        st, _, prm = http("GET", f"{base}/.well-known/oauth-protected-resource")
        assert st == 200 and prm["resource"] == base and prm["authorization_servers"] == [base]
        for path in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
            st, _, md = http("GET", base + path)
            assert st == 200 and md["issuer"] == base
            assert md["code_challenge_methods_supported"] == ["S256"]
            assert md["registration_endpoint"] == f"{base}/register"
    finally:
        server.kill()


def test_oauth_manual_flow_tokens_and_refresh(rpc, env):
    acct = make_account(rpc, "oauth user")
    server, base = _start_server(env)
    try:
        client, verifier, code = _manual_tokens(base, acct["api_key"])
        # wrong verifier fails, and burns the code
        st, _, bad = http("POST", f"{base}/token", {"grant_type": "authorization_code", "code": code,
                          "client_id": client["client_id"], "redirect_uri": REDIRECT, "code_verifier": "x" * 50}, form=True)
        assert st == 400 and bad["error"] == "invalid_grant"
        st, _, again = http("POST", f"{base}/token", {"grant_type": "authorization_code", "code": code,
                            "client_id": client["client_id"], "redirect_uri": REDIRECT, "code_verifier": verifier}, form=True)
        assert st == 400 and again["error"] == "invalid_grant"

        client, verifier, code = _manual_tokens(base, acct["api_key"])
        st, _, tok = http("POST", f"{base}/token", {"grant_type": "authorization_code", "code": code,
                          "client_id": client["client_id"], "redirect_uri": REDIRECT, "code_verifier": verifier}, form=True)
        assert st == 200 and tok["access_token"].startswith("sfo_") and tok["token_type"] == "Bearer"
        # code is single-use
        st, _, reuse = http("POST", f"{base}/token", {"grant_type": "authorization_code", "code": code,
                            "client_id": client["client_id"], "redirect_uri": REDIRECT, "code_verifier": verifier}, form=True)
        assert st == 400

        st, _, w = _mcp(base, tok["access_token"], "tools/call", {"name": "get_usage", "arguments": {}})
        assert st == 200 and w["result"]["isError"] is False
        assert w["result"]["structuredContent"]["jobs_today"] == 0
        assert_no_money(w["result"]["structuredContent"])

        # refresh rotates: new pair works, old refresh token is dead
        st, _, tok2 = http("POST", f"{base}/token", {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                           "client_id": client["client_id"]}, form=True)
        assert st == 200 and tok2["access_token"] != tok["access_token"]
        st, _, dead = http("POST", f"{base}/token", {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                           "client_id": client["client_id"]}, form=True)
        assert st == 400
        st, _, w2 = _mcp(base, tok2["access_token"], "tools/call", {"name": "get_usage", "arguments": {}})
        assert w2["result"]["isError"] is False
        # the rotated-out access token no longer works
        st, _, w3 = _mcp(base, tok["access_token"], "tools/call", {"name": "get_usage", "arguments": {}})
        assert w3["result"]["isError"] is True and "expired" in w3["result"]["content"][0]["text"]
    finally:
        server.kill()


def test_oauth_rejects_bad_requests(rpc, env):
    acct = make_account(rpc, "oauth edge")
    server, base = _start_server(env)
    try:
        st, _, e = http("POST", f"{base}/register", {"redirect_uris": ["http://evil.example/cb"]})
        assert st == 400 and e["error"] == "invalid_redirect_uri"
        st, _, client = http("POST", f"{base}/register", {"redirect_uris": [REDIRECT]})
        _, challenge = _pkce()
        # unregistered redirect: no redirect at all, plain error
        st, hdrs, body = http("GET", f"{base}/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": "https://other.example/cb",
            "code_challenge": challenge, "code_challenge_method": "S256"}))
        assert st == 400 and "Location" not in hdrs
        # no PKCE: error goes back to the registered redirect
        st, hdrs, _ = http("GET", f"{base}/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECT, "state": "s1"}))
        assert st == 302 and hdrs["Location"].startswith(REDIRECT) and "error=invalid_request" in hdrs["Location"]
        # approving with a wrong key fails; denying redirects with access_denied
        auth_url = f"{base}/authorize?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECT,
            "code_challenge": challenge, "code_challenge_method": "S256", "state": "s2"})
        st, _, bad = http("POST", f"{base}/authorize/approve", {"key": "sfb_" + "0" * 48, "client_id": client["client_id"],
                          "redirect_uri": REDIRECT, "code_challenge": challenge})
        assert st == 400 and bad["error"] == "invalid_key"
        redirect, _ = _approve_via_page(base, auth_url, "", deny=True)
        assert "error=access_denied" in redirect and "state=s2" in redirect
        # an OAuth token can't approve another client (only an account key can)
        st, _, nope = http("POST", f"{base}/authorize/approve", {"key": "sfo_" + "1" * 48, "client_id": client["client_id"],
                           "redirect_uri": REDIRECT, "code_challenge": challenge})
        assert st == 400
    finally:
        server.kill()


class _MemStorage:
    def __init__(self):
        self.tokens = None
        self.client = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, t):
        self.tokens = t

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, c):
        self.client = c


def test_mcp_sdk_oauth_client_end_to_end(rpc, env):
    """The official MCP client discovers, registers, signs in and runs a job, as Claude would."""
    buyer = make_account(rpc, "sdk buyer")
    seller = make_account(rpc, "sdk seller")
    n, o = make_node(rpc, seller["api_key"])
    server, base = _start_server(env)
    captured = {}

    async def redirect_handler(url):
        redirect, _ = await asyncio.to_thread(_approve_via_page, base, url, buyer["api_key"])
        captured["redirect"] = redirect

    async def callback_handler():
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(captured["redirect"]).query))
        return AuthorizationCodeResult(code=q["code"], state=q.get("state"))

    async def fake_node():
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            j = await asyncio.to_thread(rpc.call, "claim_job", p_node_key=n["node_key"])
            if j["job"]:
                await asyncio.to_thread(rpc.call, "complete_job", p_node_key=n["node_key"], p_job_id=j["job"]["job_id"],
                                        p_output="Mock reply: done.", p_node_tokens_in=None, p_node_tokens_out=None)
                return
            await asyncio.sleep(0.2)

    async def main():
        auth = OAuthClientProvider(
            server_url=base,
            client_metadata=OAuthClientMetadata(client_name="Claude test", redirect_uris=[REDIRECT],
                                                grant_types=["authorization_code", "refresh_token"],
                                                response_types=["code"], token_endpoint_auth_method="none"),
            storage=_MemStorage(), redirect_handler=redirect_handler, callback_handler=callback_handler)
        async with create_mcp_http_client(auth=auth) as hc:
            async with streamable_http_client(base, http_client=hc) as streams:
                async with ClientSession(streams[0], streams[1]) as s:
                    init = await s.initialize()
                    tools = {t.name for t in (await s.list_tools()).tools}
                    offers = tool_json(await s.call_tool("find_offers", {"model": "llama-3.1-8b"}))
                    node = asyncio.create_task(fake_node())
                    job = tool_json(await s.call_tool("run_job", {"prompt": "Say hi.", "offer_id": o["offer_id"],
                                                                  "wait_seconds": 20}))
                    await node
                    usage = tool_json(await s.call_tool("get_usage", {}))
                    report = tool_json(await s.call_tool("report_job", {"job_id": job["job_id"], "reason": "other"}))
                    return init, tools, offers, job, usage, report

    try:
        init, tools, offers, job, usage, report = asyncio.run(main())
    finally:
        server.kill()
    assert init.server_info.name == "spareflops"
    assert tools == {"find_offers", "run_job", "get_job", "get_usage", "report_job"}
    assert "Free" in init.instructions or "free" in init.instructions
    assert any(x["offer_id"] == o["offer_id"] for x in offers["offers"])
    assert "Two parties can read this prompt" in job["warning"]
    assert job["status"] == "done" and job["output"] == "Mock reply: done." and "seconds" in job
    assert usage["jobs_today"] == 1
    assert report["reported"] is True
    for payload in (offers, job, usage, report):
        assert_no_money(payload)


def test_account_key_header_still_works_for_other_clients(rpc, env):
    acct = make_account(rpc, "header user")
    server, base = _start_server(env)
    try:
        st, _, w = _mcp(base, acct["api_key"], "tools/call", {"name": "get_usage", "arguments": {}})
        assert st == 200 and w["result"]["isError"] is False
        # the old key-in-URL form is gone
        st, _, _ = http("POST", f"{base}?key={acct['api_key']}", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert st == 401
    finally:
        server.kill()
