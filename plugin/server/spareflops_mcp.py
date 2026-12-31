# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=2.3,<3"]
# ///
"""SpareFlops buyer connector: an MCP server (stdio) for Claude.

Lets Claude send bulk work to open-weight models running on other people's spare
GPUs, through the SpareFlops coordinator. Tools: find_offers, quote_job, run_job,
get_job, get_wallet.

Environment:
  SPAREFLOPS_API_KEY   your account key (sfb_...). Never passed as a tool argument.
  SPAREFLOPS_URL       coordinator URL (default: the SpareFlops Supabase project)
  SPAREFLOPS_ANON_KEY  publishable key (default: SpareFlops' publishable key)

The canonical copy of this file is connector/spareflops_mcp.py; plugin/server/ holds
an identical copy (a test checks they match).
"""
from __future__ import annotations

import json
import math
import os
import time
import urllib.error
import urllib.request

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError  # message reaches Claude as an is_error result

DEFAULT_URL = "https://mxmcqczkvciotfknrpab.supabase.co"
DEFAULT_ANON_KEY = "sb_publishable_Ubl1pFNlUXRsuDtKfiREnw_hM--7gvl"  # publishable: safe in clients
DEFAULT_MAX_COST_USD = 0.05

WARNING = ("Two parties can read this prompt: the seller's machine that runs it, and SpareFlops' "
           "server that passes it along. Prompts are deleted once the job is settled. "
           "Don't send passwords, keys or private data.")

INSTRUCTIONS = f"""SpareFlops runs prompts on open-weight models (Llama, Qwen, Mistral, DeepSeek)
hosted on other people's spare GPUs. It is in a test phase: balances are test credit.
Rules for using these tools:
1. Always call quote_job first and show the user the model, hardware, region, the
   maximum cost and this warning: "{WARNING}"
2. Only call run_job after the user says yes to that quote, with the offer_id from it
   and a max_cost_usd no higher than the quoted maximum unless the user agrees.
3. Never send passwords, API keys, personal data or confidential text.
4. When you use a result, say it came from <model> on a seller's <hardware> via
   SpareFlops, and give the cost. Don't present it as your own answer.
5. If an offer is marked mock, the reply is an echo and no model ran; say so."""

mcp = MCPServer("spareflops", instructions=INSTRUCTIONS, version="0.1.0")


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


def _key() -> str:
    k = os.environ.get("SPAREFLOPS_API_KEY", "").strip()
    if not k:
        raise ToolError("No SpareFlops key. Set SPAREFLOPS_API_KEY (sfb_...) in the plugin settings "
                        "or the MCP server's environment.")
    return k


def _usd(micro) -> str | None:
    if micro is None:
        return None
    v = micro / 1_000_000
    return f"${v:.6f}" if v < 0.01 else f"${v:.4f}"


def _inr(micro, rate) -> str | None:
    if micro is None or not rate:
        return None
    return f"≈ ₹{micro / 1_000_000 * float(rate):.4f} (approx.)"


def _offer_view(o: dict) -> dict:
    v = {k: o.get(k) for k in ("offer_id", "market", "model", "hardware", "region", "measured_tps",
                               "sandbox_verified", "canary_pass", "canary_total", "jobs_done", "house", "mock")}
    if o.get("market") == "gpu":
        v["price_in_per_1m"] = _usd(o.get("price_in_micro"))
        v["price_out_per_1m"] = _usd(o.get("price_out_micro"))
    else:
        v["price_per_hour"] = _usd(o.get("price_hour_micro"))
    if o.get("house"):
        v["operator"] = "Run by SpareFlops"
    if o.get("mock"):
        v["note"] = "Mock backend: replies are echoes; no model runs."
    return v


@mcp.tool()
def find_offers(model: str | None = None, market: str = "gpu") -> dict:
    """List online offers, cheapest first. Free; creates no job.

    model: optional model id, e.g. "llama-3.3-70b", "qwen-2.5-14b", "llama-3.1-8b".
    market: "gpu" (pay per estimated token) or "ram" (beta, CPU inference rented by the hour).
    """
    offers = _rpc("list_offers", p_market=market, p_model=model)
    return {"count": len(offers), "offers": [_offer_view(o) for o in offers],
            "note": "Only nodes seen in the last 90 seconds are listed."}


@mcp.tool()
def quote_job(prompt: str, model: str | None = None, offer_id: str | None = None,
              max_output_tokens: int = 512) -> dict:
    """Price a prompt before running it. Free; creates no job and sends no prompt text.

    Picks the cheapest online offer for `model` (never your own node) unless `offer_id` is given.
    Show the user the model, hardware, region, max cost and the warning, and ask before run_job.
    """
    q = _rpc("quote_job", p_api_key=_key(), p_model=model, p_offer_id=offer_id,
             p_prompt_chars=len(prompt), p_max_output_tokens=max_output_tokens)
    o = q["offer"]
    res = {"offer": _offer_view(o), "warning": q["warning"]}
    if q.get("market") == "ram":
        res.update(reservation_active=q["reservation_active"], note=q["note"])
        return res
    res.update(
        estimated_input_tokens=q["est_tokens_in"], max_output_tokens=q["max_output_tokens"],
        max_cost_usd=round(q["est_max_cost_micro"] / 1_000_000, 6),
        max_cost=_usd(q["est_max_cost_micro"]), max_cost_inr=_inr(q["est_max_cost_micro"], q.get("inr_rate")),
        minimum_charge=_usd(q["min_charge_micro"]), balance=_usd(q["balance_micro"]),
        tokens_note=q["tokens_note"],
        next_step="Show this quote and warning to the user. If they agree, call run_job with this offer_id "
                  "and max_cost_usd.")
    return res


@mcp.tool()
def run_job(prompt: str, offer_id: str, max_cost_usd: float, max_output_tokens: int = 512,
            wait_seconds: int = 90) -> dict:
    """Run a prompt on a seller's machine and charge up to max_cost_usd (test credit in v1).

    Only call this after quote_job, after showing the user the quote and the warning, and after
    the user said yes. The seller's machine and SpareFlops' relay can read the prompt: never send
    passwords, keys or private data. Waits up to wait_seconds for the result; if it isn't done,
    use get_job with the returned job_id. Cost never exceeds max_cost_usd.
    """
    cap = int(math.floor(max_cost_usd * 1_000_000))
    r = _rpc("run_job", p_api_key=_key(), p_offer_id=offer_id, p_prompt=prompt,
             p_max_cost_micro=cap, p_max_output_tokens=max_output_tokens)
    deadline = time.monotonic() + max(0, min(wait_seconds, 300))
    job = None
    while True:
        job = _rpc("get_job", p_api_key=_key(), p_job_id=r["job_id"])
        if job["status"] not in ("queued", "running") or time.monotonic() >= deadline:
            break
        time.sleep(1.0)
    return _job_view(job)


def _job_view(j: dict) -> dict:
    v = {"job_id": j["job_id"], "status": j["status"], "model": j["model"],
         "hardware": j["hardware"], "region": j["region"]}
    if j["status"] == "done":
        v.update(output=j["output"], estimated_tokens_in=j["est_tokens_in"],
                 estimated_tokens_out=j["est_tokens_out"], cost=_usd(j["cost_micro"]),
                 cost_usd=j["cost_micro"] / 1_000_000, receipt=j["receipt"], receipt_signature=j["receipt_sig"],
                 attribution=f"Reply from {j['model']} on a seller's {j['hardware']} ({j['region']}) via SpareFlops.")
        if j.get("mock"):
            v["note"] = "Mock backend: this is an echo, no model ran."
        if j.get("house"):
            v["operator"] = "Run by SpareFlops"
    elif j["status"] in ("failed", "expired"):
        v.update(charged="$0", refunded=_usd(j["refunded_micro"]), reason=j["fail_reason"])
    else:
        v["note"] = "Still running. Call get_job with this job_id."
    return v


@mcp.tool()
def get_job(job_id: str) -> dict:
    """Status, output and final cost of one of your jobs. Free."""
    return _job_view(_rpc("get_job", p_api_key=_key(), p_job_id=job_id))


@mcp.tool()
def get_wallet() -> dict:
    """Your balance, money held for running jobs, seller earnings and recent jobs. Free."""
    w = _rpc("get_wallet", p_api_key=_key())
    return {"balance": _usd(w["balance_micro"]), "balance_inr": _inr(w["balance_micro"], w.get("inr_rate")),
            "held_for_running_jobs": _usd(w["held_micro"]),
            "pending_seller_earnings": _usd(w["pending_earnings_micro"]),
            "test_credit": w["test_credit"],
            "note": "Test phase: credit can't be withdrawn and earnings are never paid out." if w["test_credit"] else None,
            "recent_jobs": [{"job_id": j["job_id"], "status": j["status"], "model": j["model"],
                             "cost": _usd(j["cost_micro"])} for j in w["jobs"]]}


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
