# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=2.3,<3"]
# ///
"""SpareFlops connector: an MCP server (stdio) for Claude.

SpareFlops is a free, open-source network where volunteers share spare GPUs (and, in beta,
high-RAM machines) to run open-weight models. This server lets Claude send work to it.
Tools: find_offers, run_job, get_job, get_usage, report_job.

Account: SPAREFLOPS_API_KEY (sfb_...) if set; otherwise the key in ~/.spareflops/config.json;
otherwise a new account is created on first use and saved there (mode 0600).

Environment:
  SPAREFLOPS_API_KEY   your account key (optional). Never passed as a tool argument.
  SPAREFLOPS_HOME      where config.json lives (default ~/.spareflops)
  SPAREFLOPS_URL       coordinator URL (default: the SpareFlops Supabase project)
  SPAREFLOPS_ANON_KEY  publishable key (default: SpareFlops' publishable key)

The canonical copy of this file is connector/spareflops_mcp.py; plugin/server/ holds
an identical copy (a test checks they match).
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError  # message reaches Claude as an is_error result

DEFAULT_URL = "https://mxmcqczkvciotfknrpab.supabase.co"
DEFAULT_ANON_KEY = "sb_publishable_Ubl1pFNlUXRsuDtKfiREnw_hM--7gvl"  # publishable: safe in clients
MAX_WAIT_S = 300

WARNING = ("Two parties can read this prompt: the volunteer's machine that runs it, and SpareFlops' "
           "server that passes it along. Prompts are deleted once the job is finished. "
           "Don't send passwords, keys or private data.")

INSTRUCTIONS = f"""SpareFlops is a free, open-source network: volunteers share spare GPUs to run
open-weight models (Llama, Qwen, Mistral, DeepSeek). Nothing costs money; fair-use limits apply.
Rules for using these tools:
1. Before the first job in a conversation, tell the user once: "{WARNING}"
2. Never send passwords, API keys, personal data or confidential text. Strip them first,
   or don't offload.
3. When you use a result, say it came from <model> on a volunteer's <hardware> via
   SpareFlops. Don't present it as your own answer, and check it before relying on it.
4. If an offer or job is marked mock, the reply is an echo and no model ran; say so.
5. If a reply is clearly harmful, spam, or plainly from the wrong model, call report_job.
6. If no machine is online for a model, say so; don't retry in a loop."""

mcp = MCPServer("spareflops", instructions=INSTRUCTIONS, version="0.2.0")
_key_lock = threading.Lock()


def _rpc(fn: str, **args):
    url = (os.environ.get("SPAREFLOPS_URL") or DEFAULT_URL).rstrip("/")
    req = urllib.request.Request(
        f"{url}/rest/v1/rpc/{fn}",
        data=json.dumps({k: v for k, v in args.items() if v is not None}).encode(), method="POST",
        headers={"apikey": os.environ.get("SPAREFLOPS_ANON_KEY") or DEFAULT_ANON_KEY,
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}")
        except ValueError:
            err = {}
        msg = err.get("message") or f"HTTP {e.code}"
        raise ToolError(msg + (f": {err['hint']}" if err.get("hint") else "")) from None
    except urllib.error.URLError as e:
        raise ToolError(f"SpareFlops is unreachable: {e.reason}") from None


def _config_path() -> Path:
    return Path(os.environ.get("SPAREFLOPS_HOME") or Path.home() / ".spareflops") / "config.json"


def _load_config() -> dict:
    try:
        return json.loads(_config_path().read_text())
    except (OSError, ValueError):
        return {}


def _save_key(key: str) -> None:
    p = _config_path()
    p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    cfg = _load_config()
    cfg["api_key"] = key
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, p)
    os.chmod(p, 0o600)


def _key() -> str:
    """The account key: env, then config file, else create an account and save it."""
    k = os.environ.get("SPAREFLOPS_API_KEY", "").strip()
    if k.startswith(("sfb_", "sfo_")):
        return k
    with _key_lock:
        k = str(_load_config().get("api_key") or "")
        if k.startswith("sfb_"):
            return k
        acct = _rpc("create_account", p_display_name="Claude Code user")
        _save_key(acct["api_key"])
        return acct["api_key"]


def _offer_view(o: dict) -> dict:
    v = {k: o.get(k) for k in ("offer_id", "market", "model", "node_name", "hardware", "region", "measured_tps",
                               "queued", "sandbox_verified", "jobs_done", "house", "mock")}
    if o.get("house"):
        v["operator"] = "Run by SpareFlops"
    if o.get("mock"):
        v["note"] = "Mock backend: replies are echoes; no model runs."
    return v


def _job_view(j: dict) -> dict:
    v = {"job_id": j["job_id"], "status": j["status"], "model": j["model"],
         "hardware": j["hardware"], "region": j["region"]}
    if j["status"] == "done":
        v.update(output=j["output"], estimated_tokens_in=j["est_tokens_in"],
                 estimated_tokens_out=j["est_tokens_out"], seconds=j.get("seconds"),
                 receipt=j["receipt"], receipt_signature=j["receipt_sig"],
                 attribution=f"Reply from {j['model']} on a volunteer's {j['hardware']} ({j['region']}) via SpareFlops.")
        if j.get("mock"):
            v["note"] = "Mock backend: this is an echo, no model ran."
        if j.get("house"):
            v["operator"] = "Run by SpareFlops"
    elif j["status"] in ("failed", "expired"):
        v.update(reason=j["fail_reason"], note="No reply came back. Try again; another machine may pick it up.")
    else:
        v["note"] = "Still running. Call get_job with this job_id."
    return v


@mcp.tool()
def find_offers(model: str | None = None, market: str = "gpu") -> dict:
    """List machines online now, fastest and least busy first. Creates no job.

    model: optional model id, e.g. "llama-3.3-70b", "qwen-2.5-14b", "llama-3.1-8b".
    market: "gpu" or "ram" (beta: big models on high-memory CPU machines).
    """
    offers = _rpc("list_offers", p_market=market, p_model=model)
    return {"count": len(offers), "offers": [_offer_view(o) for o in offers],
            "note": "Only machines seen in the last 90 seconds are listed."}


@mcp.tool()
def run_job(prompt: str, model: str | None = None, offer_id: str | None = None,
            max_output_tokens: int = 512, wait_seconds: int = 90) -> dict:
    """Run a prompt on a volunteer's machine. Free; fair-use limits apply.

    Give `model` (SpareFlops picks the fastest, least busy machine that isn't yours) or an
    `offer_id` from find_offers. The volunteer's machine and SpareFlops' server can read the
    prompt: before the first job in a conversation tell the user so, and never send passwords,
    keys or private data. Waits up to wait_seconds for the reply; if it isn't done, use get_job.
    """
    key = _key()
    r = _rpc("run_job", p_api_key=key, p_prompt=prompt, p_model=model, p_offer_id=offer_id,
             p_max_output_tokens=max_output_tokens)
    deadline = time.monotonic() + max(0, min(wait_seconds, MAX_WAIT_S))
    while True:
        job = _rpc("get_job", p_api_key=key, p_job_id=r["job_id"])
        if job["status"] not in ("queued", "running") or time.monotonic() >= deadline:
            break
        time.sleep(1.0)
    view = _job_view(job)
    view["warning"] = r["warning"]
    return view


@mcp.tool()
def get_job(job_id: str) -> dict:
    """Status and reply of one of your jobs."""
    return _job_view(_rpc("get_job", p_api_key=_key(), p_job_id=job_id))


@mcp.tool()
def get_usage() -> dict:
    """Today's jobs and prompt characters against the fair-use limits, recent jobs, and what your own
    machines have served."""
    u = _rpc("get_usage", p_api_key=_key())
    return {"jobs_today": u["jobs_today"], "chars_today": u["chars_today"], "resets_at": u["resets_at"],
            "limits": u["limits"],
            "recent_jobs": [{"job_id": j["job_id"], "status": j["status"], "model": j["model"],
                             "seconds": j.get("seconds")} for j in u["jobs"]],
            "served_by_your_machines": {"jobs": u["served"]["jobs"], "estimated_tokens": u["served"]["tokens"]},
            "your_nodes": [{"name": n["name"], "online": n["online"], "jobs_done": n["jobs_done"],
                            "hidden": n["hidden"]} for n in u["nodes"]]}


@mcp.tool()
def report_job(job_id: str, reason: str) -> dict:
    """Report a reply you got: reason is "harmful", "wrong_model", "spam" or "other".
    One report per job. Machines reported by several people are hidden until reviewed."""
    return _rpc("report_job", p_api_key=_key(), p_job_id=job_id, p_reason=reason)


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
