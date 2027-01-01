"""`spareflops`: share your spare GPU or RAM with SpareFlops, the free open-source compute network.

  spareflops start --model llama-3.1-8b   one command: sets everything up the first time, then serves jobs
  spareflops init --key sfb_...           link this machine to an existing account (or --new-account NAME)
  spareflops check                        prove the sandbox, measure speed, register the node
  spareflops offer --model M [--market ram]
  spareflops status | pause | stats | logs | uninstall
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from types import SimpleNamespace

from . import __version__, backends, config, sandbox
from .rpc import Client, RpcError

HEARTBEAT_SECONDS = 30
DEFAULT_MODEL = "llama-3.1-8b"
GPU_MODELS = ("llama-3.1-8b", "qwen-2.5-14b", "mistral-small-24b", "deepseek-r1-32b", "llama-3.3-70b")
RAM_MODELS = ("llama-3.3-70b", "qwen-2.5-72b", "deepseek-r1-70b")
BENCH_PROMPT = ("Explain in three short paragraphs why the sky looks blue during the day "
                "and red at sunset. Use plain words.")


def out(line: str = "") -> None:
    print(line, flush=True)


def fail(msg: str, code: int = 1) -> int:
    print(msg, file=sys.stderr, flush=True)
    return code


def log(event: str, **fields) -> None:
    """Append one line to node.log. Never logs prompt or reply text."""
    fields.pop("prompt", None)
    fields.pop("output", None)
    line = datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "  " + event + "  " + \
        "  ".join(f"{k}={v}" for k, v in fields.items())
    config.home().mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(config.log_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(line + "\n")


def detect_hardware() -> str:
    if shutil.which("nvidia-smi"):
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
                               capture_output=True, text=True, timeout=10)
            gpus = [l.strip() for l in r.stdout.splitlines() if l.strip()]
            if gpus:
                return "; ".join(gpus)[:120]
        except Exception:
            pass
    cpu, ram_gb = platform.processor() or platform.machine(), None
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
        with open("/proc/meminfo") as f:
            ram_gb = round(int(f.readline().split()[1]) / 1024 / 1024)
    except OSError:
        pass
    return (f"{cpu}, {ram_gb} GB RAM" if ram_gb else cpu)[:120]


def need(cfg: dict, *keys: str) -> str | None:
    for k in keys:
        if not cfg.get(k):
            return {"api_key": "Run `spareflops start --model llama-3.1-8b` (sets everything up) "
                               "or `spareflops init --key sfb_...` first.",
                    "node_key": "Run `spareflops check` first; it registers this node."}.get(k, f"missing {k}")
    return None


def market_for(model: str, market: str | None) -> str:
    if market:
        return market
    return "ram" if model in RAM_MODELS and model not in GPU_MODELS else "gpu"


# ---------------------------------------------------------------- verbs

def cmd_init(a, client: Client) -> int:
    cfg = config.load()
    if a.backend_url:
        try:
            backends.check_local_url(a.backend_url)
        except backends.RemoteBackendRefused as e:
            return fail(str(e), 3)
    if a.new_account is not None:
        try:
            r = client.call("create_account", p_display_name=a.new_account or "Guest")
        except RpcError as e:
            return fail(f"Could not create an account: {e}")
        cfg["api_key"] = r["api_key"]
        out(f"Created account {r['display_name']!r}.")
        out(f"Account key (private; saved in {config.config_path()}): {r['api_key']}")
        out("Use the same key to sign in on the website or in Claude.")
    elif a.key:
        if not a.key.startswith("sfb_"):
            return fail("Account keys start with sfb_.")
        cfg["api_key"] = a.key
    elif not cfg.get("api_key"):
        return fail("Give --key sfb_... (from the website's Account page) or --new-account NAME.")
    try:
        client.call("get_usage", p_api_key=cfg["api_key"])
    except RpcError as e:
        return fail(f"That key did not work: {e}")
    cfg.update(backend=a.backend, backend_url=a.backend_url or backends.DEFAULT_URLS.get(a.backend),
               backend_model=a.backend_model, name=a.name or cfg.get("name") or platform.node()[:60] or "node",
               region=a.region or cfg.get("region") or "unknown",
               hardware=a.hardware or detect_hardware(), coordinator=client.url)
    config.save(cfg)
    out(f"Found {cfg['hardware']}.")
    out(f"Backend: {cfg['backend']}" + (f" at {cfg['backend_url']}" if cfg['backend_url'] else
                                        " (replies are echoes; no model runs)"))
    out(f"Linked. Settings saved in {config.config_path()} (readable only by you).")
    out("Next: spareflops check")
    return 0


def cmd_check(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "api_key")):
        return fail(m)
    p = sandbox.probe(client.url)
    real_backend = cfg.get("backend") != "mock"
    out(f"Sandbox  job could not read your home folder     {'ok' if p['home_hidden'] else 'FAILED'}")
    out(f"Sandbox  job could not reach the network          {'ok' if p['network_blocked'] else 'FAILED'}")
    for e in p["errors"]:
        out(f"         {e}")
    verified = p["verified"] and not real_backend
    if real_backend:
        out("Sandbox  the model server runs outside this sandbox, so this node is listed as "
            "'sandbox not verified'. See README: run it in a container with no network.")
    elif not p["verified"]:
        out("Sandbox  not verified. The node can still run, listed as 'sandbox not verified'.")
    cfg["sandbox_verified"] = verified

    try:
        be = backends.make(cfg)
        model = cfg.get("model") or DEFAULT_MODEL
        t0 = time.monotonic(); total = 0
        for _ in range(3):
            total += be.generate(model, BENCH_PROMPT, 256)["tokens_out"]
        tps = round(total / max(time.monotonic() - t0, 1e-3), 1)
    except backends.RemoteBackendRefused as e:
        return fail(str(e), 3)
    except Exception as e:
        return fail(f"Speed    backend did not answer: {e}")
    out(f"Speed    {cfg['backend']} backend: {tps} tokens/s (3 runs)"
        + ("  [mock: not a real model]" if cfg["backend"] == "mock" else ""))
    cfg["measured_tps"] = tps

    if cfg.get("node_key") and not getattr(a, "reregister", False):
        config.save(cfg)
        out("Node already registered. Use --reregister to register it again with these results.")
        return 0
    try:
        r = client.call("register_node", p_api_key=cfg["api_key"], p_name=cfg["name"],
                        p_hardware=cfg["hardware"], p_region=cfg["region"],
                        p_os=f"{platform.system()} {platform.release()}"[:40],
                        p_backend=cfg["backend"], p_sandbox_verified=verified, p_measured_tps=tps)
    except RpcError as e:
        return fail(f"Could not register the node: {e}")
    cfg.update(node_id=r["node_id"], node_key=r["node_key"])
    cfg.pop("offers", None)
    config.save(cfg)
    out(f"Registered node {cfg['name']!r}. Next: spareflops offer --model {cfg.get('model') or DEFAULT_MODEL}")
    return 0


def cmd_offer(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "api_key", "node_key")):
        return fail(m)
    market = market_for(a.model, a.market)
    try:
        r = client.call("set_offer", p_node_key=cfg["node_key"], p_market=market, p_model=a.model)
    except RpcError as e:
        return fail(f"Offer refused: {e}")
    cfg["model"] = a.model
    cfg.setdefault("offers", {})[market] = r["offer_id"]
    config.save(cfg)
    out(f"Sharing {a.model} on the {market.upper()} list" + (" (RAM beta)" if market == "ram" else "") + ".")
    if not getattr(a, "quiet_next", False):
        out("Next: spareflops start")
    return 0


def quickstart(a, client: Client) -> int:
    """First run of `start`: create an account, check, register and publish an offer."""
    cfg = config.load()
    model = a.model or cfg.get("model") or DEFAULT_MODEL
    steps = []
    if not cfg.get("api_key"):
        steps.append("account")
    if not cfg.get("node_key"):
        steps.append("check")
    if a.model and a.model != cfg.get("model") or not cfg.get("offers"):
        steps.append("offer")
    if not steps:
        return 0
    if model not in GPU_MODELS + RAM_MODELS:
        return fail(f"Unknown model {model!r}. GPU: {', '.join(GPU_MODELS)}. RAM (beta): {', '.join(RAM_MODELS)}.")
    total, i = len(steps), 0
    out(f"Setting up this machine to share {model} ({total} step{'s' if total > 1 else ''}).")
    if "account" in steps:
        i += 1
        out(f"[{i}/{total}] Creating a contributor account")
        rc = cmd_init(SimpleNamespace(new_account=a.name or "Guest", key=None, backend=a.backend,
                                      backend_url=a.backend_url, backend_model=a.backend_model,
                                      name=a.name, region=a.region, hardware=None), client)
        if rc:
            return rc
    if "check" in steps:
        i += 1
        out(f"[{i}/{total}] Checking the sandbox and measuring speed")
        cfg = config.load()
        cfg["model"] = model
        config.save(cfg)
        rc = cmd_check(SimpleNamespace(reregister=False), client)
        if rc:
            return rc
    if "offer" in steps:
        i += 1
        out(f"[{i}/{total}] Publishing your offer")
        rc = cmd_offer(SimpleNamespace(model=model, market=a.market, quiet_next=True), client)
        if rc:
            return rc
    out("Set up. Change anything later with `spareflops init`, `check` or `offer`.")
    return 0


def serve_one(client: Client, cfg: dict, be) -> bool:
    """Claim and run one job. Returns True if a job was handled."""
    r = client.call("claim_job", p_node_key=cfg["node_key"])
    job = r.get("job")
    if not job:
        return False
    jid = job["job_id"]
    t0 = time.monotonic()
    try:
        res = be.generate(job["model"], job["prompt"], job["max_output_tokens"])
    except Exception as e:
        client.call("fail_job", p_node_key=cfg["node_key"], p_job_id=jid, p_reason=str(e)[:200])
        log("job_failed", job=jid[:8], reason=type(e).__name__)
        out(f"{datetime.now():%H:%M}  job {jid[:8]}  failed ({type(e).__name__})")
        return True
    done = client.call("complete_job", p_node_key=cfg["node_key"], p_job_id=jid, p_output=res["text"],
                       p_node_tokens_in=res["tokens_in"], p_node_tokens_out=res["tokens_out"])
    secs = time.monotonic() - t0
    log("job_done", job=jid[:8], tokens_in=res["tokens_in"], tokens_out=res["tokens_out"],
        seconds=f"{secs:.2f}", strike=done["strike"])
    out(f"{datetime.now():%H:%M}  job {jid[:8]}  {res['tokens_in']} in / {res['tokens_out']} out  "
        f"served in {secs:.1f} s")
    return True


def cmd_start(a, client: Client) -> int:
    rc = quickstart(a, client)
    if rc:
        return rc
    cfg = config.load()
    if (m := need(cfg, "api_key", "node_key")):
        return fail(m)
    try:
        be = backends.make(cfg)
    except backends.RemoteBackendRefused as e:
        return fail(str(e), 3)
    stop = {"now": False}

    def _stop(*_):
        stop["now"] = True
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    last_beat, served, offline = 0.0, 0, False
    try:
        while not stop["now"]:
            try:
                if time.monotonic() - last_beat >= HEARTBEAT_SECONDS:
                    client.call("heartbeat", p_node_key=cfg["node_key"], p_status="online")
                    if last_beat == 0.0 or offline:
                        out(f"Online as {cfg['name']!r}, sharing {cfg.get('model', '?')}. Backend: {cfg['backend']}"
                            + (" (mock: replies are echoes)" if cfg["backend"] == "mock" else "")
                            + ". Ctrl-C or `spareflops pause` to stop.")
                        log("online")
                    last_beat, offline = time.monotonic(), False
                if serve_one(client, cfg, be):
                    served += 1
                    if a.max_jobs and served >= a.max_jobs:
                        break
                    continue
            except RpcError as e:
                if e.code == "unreachable":
                    if not offline:
                        out(f"Offline: SpareFlops unreachable. Retrying every {a.poll * 5:.0f} s.")
                        log("offline")
                    offline = True
                    time.sleep(a.poll * 5)
                    continue
                out(f"SpareFlops said: {e}")
                log("rpc_error", code=e.code)
            time.sleep(a.poll)
    finally:
        try:
            client.call("heartbeat", p_node_key=cfg["node_key"], p_status="paused")
            out(f"Paused. Not taking jobs. Served {served} job{'s' if served != 1 else ''} this session. Thank you.")
            log("paused")
        except RpcError:
            pass
    return 0


def _usage(client: Client, cfg: dict):
    return client.call("get_usage", p_api_key=cfg["api_key"])


def cmd_status(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "api_key")):
        return fail(m)
    out(f"Node       {cfg.get('name', '-')}  ({cfg.get('hardware', '-')})")
    out(f"Model      {cfg.get('model', '-')}")
    out(f"Backend    {cfg.get('backend', '-')} {cfg.get('backend_url') or ''}")
    out(f"Sandbox    {'verified' if cfg.get('sandbox_verified') else 'not verified'}")
    try:
        u = _usage(client, cfg)
    except RpcError as e:
        return fail(f"SpareFlops: {e}")
    me = next((n for n in u["nodes"] if n["node_id"] == cfg.get("node_id")), None)
    if me:
        state = "hidden: " + (me["hidden_reason"] or "under review") if me["hidden"] else \
            "online" if me["online"] else "paused" if me["status"] == "paused" else "offline"
        out(f"Status     {state}  (last seen {me['last_seen'] or 'never'})")
        out(f"Served     {me['jobs_done']} jobs, {me['tokens_served']} estimated tokens   "
            f"strikes {me['strikes']}   reports {me['reports']}   measured {me['measured_tps']} tok/s")
    else:
        out("Status     not registered (run `spareflops check`)")
    return 0


def cmd_pause(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "node_key")):
        return fail(m)
    try:
        client.call("heartbeat", p_node_key=cfg["node_key"], p_status="paused")
    except RpcError as e:
        return fail(f"SpareFlops: {e}")
    log("paused")
    out("Paused. Your offer is hidden until you run `spareflops start` again.")
    return 0


def cmd_stats(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "api_key")):
        return fail(m)
    try:
        u = _usage(client, cfg)
    except RpcError as e:
        return fail(f"SpareFlops: {e}")
    s = u["served"]
    out(f"{'job':10} {'model':18} {'status':8} {'tokens in/out':>14}")
    for j in s["recent"]:
        out(f"{j['job_id'][:8]:10} {j['model']:18} {j['status']:8} "
            f"{str(j['est_tokens_in'] or '-') + '/' + str(j['est_tokens_out'] or '-'):>14}")
    out(f"Served in total: {s['jobs']} jobs, {s['tokens']} estimated tokens. Thank you for sharing.")
    return 0


def cmd_logs(a, client: Client) -> int:
    p = config.log_path()
    if not p.exists():
        out("No log yet.")
        return 0
    for line in p.read_text().splitlines()[-a.n:]:
        out(line)
    return 0


def cmd_uninstall(a, client: Client) -> int:
    cfg = config.load()
    if not a.yes:
        if not sys.stdin.isatty():
            return fail("Pass --yes to remove the node's key and settings.")
        if input(f"Remove {config.home()} (account key, node key, settings, log)? [y/N] ").strip().lower() != "y":
            out("Nothing removed.")
            return 0
    if cfg.get("node_key"):
        try:
            client.call("heartbeat", p_node_key=cfg["node_key"], p_status="paused")
        except RpcError:
            pass
    shutil.rmtree(config.home(), ignore_errors=True)
    out(f"Removed {config.home()}. To remove the program: pip uninstall spareflops")
    return 0


def _backend_args(s):
    s.add_argument("--backend", choices=backends.BACKENDS, default="mock")
    s.add_argument("--backend-url", help="local model server, e.g. http://127.0.0.1:11434")
    s.add_argument("--backend-model", help="model tag in your backend, e.g. llama3.1:8b")
    s.add_argument("--name", help="node name shown on the contributors list")
    s.add_argument("--region")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="spareflops", description="Share your spare GPU or RAM with SpareFlops (free, open source)")
    p.add_argument("--version", action="version", version=f"spareflops {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("start", help="go online and serve jobs (sets everything up on first run)")
    s.add_argument("--model", help=f"model to share (default {DEFAULT_MODEL})")
    s.add_argument("--market", choices=("gpu", "ram"))
    _backend_args(s)
    s.add_argument("--poll", type=float, default=2.0, help="seconds between job checks")
    s.add_argument("--max-jobs", type=int, default=0, help="stop after N jobs (testing)")
    s.set_defaults(fn=cmd_start)

    s = sub.add_parser("init", help="link this machine to an account")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--key", help="account key from the website (sfb_...)")
    g.add_argument("--new-account", metavar="NAME", help="create a new account")
    _backend_args(s)
    s.add_argument("--hardware")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("check", help="sandbox self-test, speed test, register")
    s.add_argument("--reregister", action="store_true")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("offer", help="choose the model you share")
    s.add_argument("--model", required=True)
    s.add_argument("--market", choices=("gpu", "ram"))
    s.set_defaults(fn=cmd_offer)

    for name, fn, h in (("status", cmd_status, "show node status"), ("pause", cmd_pause, "stop taking jobs"),
                        ("stats", cmd_stats, "jobs and tokens you served")):
        sub.add_parser(name, help=h).set_defaults(fn=fn)
    s = sub.add_parser("logs", help="job ids and token counts (never prompt text)")
    s.add_argument("-n", type=int, default=50)
    s.set_defaults(fn=cmd_logs)
    s = sub.add_parser("uninstall", help="remove keys, settings and log")
    s.add_argument("--yes", action="store_true")
    s.set_defaults(fn=cmd_uninstall)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    cfg = config.load()
    client = Client(url=os.environ.get("SPAREFLOPS_URL") or cfg.get("coordinator"))
    return a.fn(a, client)


if __name__ == "__main__":
    raise SystemExit(main())
