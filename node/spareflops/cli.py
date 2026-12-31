"""`spareflops`: the seller node CLI.

  spareflops init --key sfb_...        link this machine to your account (or --new-account NAME)
  spareflops check                     prove the sandbox, measure speed, register the node
  spareflops offer --model M --in 0.20 --out 0.60     (GPU, USD per 1M tokens)
  spareflops offer --market ram --model M --hour 0.40  (RAM beta, USD per hour)
  spareflops start                     go online and serve jobs (Ctrl-C to stop)
  spareflops status | pause | earnings | logs | uninstall
"""
from __future__ import annotations

import argparse
import math
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime

from . import __version__, backends, config, sandbox
from .rpc import Client, RpcError

HEARTBEAT_SECONDS = 30
BENCH_PROMPT = ("Explain in three short paragraphs why the sky looks blue during the day "
                "and red at sunset. Use plain words.")


def usd(micro) -> str:
    if micro is None:
        return "-"
    v = micro / 1_000_000
    return f"${v:,.6f}" if abs(v) < 0.01 else f"${v:,.4f}" if abs(v) < 1 else f"${v:,.2f}"


def to_micro(usd_value: float) -> int:
    return int(round(usd_value * 1_000_000))


def out(line: str = "") -> None:
    print(line, flush=True)


def fail(msg: str, code: int = 1) -> int:
    print(msg, file=sys.stderr, flush=True)
    return code


def log(event: str, **fields) -> None:
    """Append one line to node.log. Never logs prompt or output text."""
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
            return {"api_key": "Run `spareflops init --key sfb_...` first.",
                    "node_key": "Run `spareflops check` first; it registers this node."}.get(k, f"missing {k}")
    return None


# ---------------------------------------------------------------- verbs

def cmd_init(a, client: Client) -> int:
    cfg = config.load()
    if a.backend_url:
        try:
            backends.check_local_url(a.backend_url)
        except backends.RemoteBackendRefused as e:
            return fail(str(e), 3)
    if a.new_account:
        try:
            r = client.call("create_account", p_display_name=a.new_account)
        except RpcError as e:
            return fail(f"Could not create an account: {e}")
        cfg["api_key"] = r["api_key"]
        out(f"Created account {a.new_account!r}. {r['note']}")
        out(f"Account key (secret; saved in {config.config_path()}): {r['api_key']}")
        out("Use the same key in the Claude Code plugin. Anyone with it can spend your balance.")
    elif a.key:
        if not a.key.startswith("sfb_"):
            return fail("Account keys start with sfb_.")
        cfg["api_key"] = a.key
    elif not cfg.get("api_key"):
        return fail("Give --key sfb_... (from the website's Account page) or --new-account NAME.")
    try:
        client.call("get_wallet", p_api_key=cfg["api_key"])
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
        model = cfg.get("model") or "llama-3.1-8b"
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

    if cfg.get("node_key") and not a.reregister:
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
    config.save(cfg)
    out(f"Registered node {cfg['name']!r}. Next: spareflops offer")
    return 0


def cmd_offer(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "api_key", "node_key")):
        return fail(m)
    try:
        if a.market == "gpu":
            if a.price_in is None or a.price_out is None:
                return fail("GPU offers need --in and --out (USD per 1M tokens).")
            r = client.call("set_offer", p_node_key=cfg["node_key"], p_market="gpu", p_model=a.model,
                            p_price_in_micro=to_micro(a.price_in), p_price_out_micro=to_micro(a.price_out))
            keep = r["seller_share_bps"] / 10000
            out(f"Saved {a.model}: {usd(r['price_in_micro'])} in / {usd(r['price_out_micro'])} out per 1M tokens.")
            out(f"You keep {keep:.0%}: {usd(math.floor(r['price_out_micro'] * keep))} per 1M output tokens.")
        else:
            if a.hour is None:
                return fail("RAM offers need --hour (USD per reserved hour).")
            r = client.call("set_offer", p_node_key=cfg["node_key"], p_market="ram", p_model=a.model,
                            p_price_hour_micro=to_micro(a.hour))
            keep = r["seller_share_bps"] / 10000
            out(f"Saved {a.model} (RAM beta): {usd(r['price_hour_micro'])} per hour; "
                f"you keep {usd(math.floor(r['price_hour_micro'] * keep))}.")
    except RpcError as e:
        return fail(f"Offer refused: {e}")
    cfg["model"] = a.model
    cfg.setdefault("offers", {})[a.market] = r["offer_id"]
    config.save(cfg)
    out("Test phase: earnings are test credit and are never paid out.")
    out("Next: spareflops start")
    return 0


def serve_one(client: Client, cfg: dict, be) -> bool:
    """Claim and run one job. Returns True if a job was handled."""
    r = client.call("claim_job", p_node_key=cfg["node_key"])
    job = r.get("job")
    if not job:
        return False
    jid = job["job_id"]
    try:
        res = be.generate(job["model"], job["prompt"], job["max_output_tokens"])
    except Exception as e:
        client.call("fail_job", p_node_key=cfg["node_key"], p_job_id=jid, p_reason=str(e)[:200])
        log("job_failed", job=jid[:8], reason=type(e).__name__)
        out(f"{datetime.now():%H:%M}  job {jid[:8]}  failed ({type(e).__name__}); buyer refunded in full")
        return True
    done = client.call("complete_job", p_node_key=cfg["node_key"], p_job_id=jid, p_output=res["text"],
                       p_node_tokens_in=res["tokens_in"], p_node_tokens_out=res["tokens_out"])
    log("job_done", job=jid[:8], tokens_in=res["tokens_in"], tokens_out=res["tokens_out"],
        earned_micro=done["seller_micro"], strike=done["strike"])
    out(f"{datetime.now():%H:%M}  job {jid[:8]}  {res['tokens_in']} in / {res['tokens_out']} out  "
        f"earned {usd(done['seller_micro'])} (test credit)")
    return True


def cmd_start(a, client: Client) -> int:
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
                        out(f"Online as {cfg['name']!r}. Backend: {cfg['backend']}"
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
                        out(f"Offline: coordinator unreachable. Retrying every {a.poll * 5:.0f} s.")
                        log("offline")
                    offline = True
                    time.sleep(a.poll * 5)
                    continue
                out(f"Coordinator said: {e}")
                log("rpc_error", code=e.code)
            time.sleep(a.poll)
    finally:
        try:
            client.call("heartbeat", p_node_key=cfg["node_key"], p_status="paused")
            out("Paused. Not taking jobs.")
            log("paused")
        except RpcError:
            pass
    return 0


def cmd_status(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "api_key")):
        return fail(m)
    out(f"Node       {cfg.get('name', '-')}  ({cfg.get('hardware', '-')})")
    out(f"Backend    {cfg.get('backend', '-')} {cfg.get('backend_url') or ''}")
    out(f"Sandbox    {'verified' if cfg.get('sandbox_verified') else 'not verified'}")
    try:
        w = client.call("get_wallet", p_api_key=cfg["api_key"])
    except RpcError as e:
        return fail(f"Coordinator: {e}")
    me = next((n for n in w["nodes"] if n["node_id"] == cfg.get("node_id")), None)
    if me:
        out(f"Status     {'online' if me['online'] else me['status'] if me['status'] == 'paused' else 'offline'}"
            f"  (last seen {me['last_seen'] or 'never'})")
        out(f"Jobs done  {me['jobs_done']}   strikes {me['strikes']}   measured {me['measured_tps']} tok/s")
    else:
        out("Status     not registered (run `spareflops check`)")
    out(f"Earnings   {usd(w['pending_earnings_micro'])} pending (test credit, not payable)")
    return 0


def cmd_pause(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "node_key")):
        return fail(m)
    try:
        client.call("heartbeat", p_node_key=cfg["node_key"], p_status="paused")
    except RpcError as e:
        return fail(f"Coordinator: {e}")
    log("paused")
    out("Paused. Your offer is hidden until you run `spareflops start` again.")
    return 0


def cmd_earnings(a, client: Client) -> int:
    cfg = config.load()
    if (m := need(cfg, "api_key")):
        return fail(m)
    try:
        w = client.call("get_wallet", p_api_key=cfg["api_key"])
    except RpcError as e:
        return fail(f"Coordinator: {e}")
    out(f"{'job':10} {'model':18} {'tokens in/out':>14} {'gross':>12} {'fee':>12} {'net':>12}")
    for j in w["served"]:
        if j["status"] != "done":
            continue
        out(f"{j['job_id'][:8]:10} {j['model']:18} {str(j['est_tokens_in']) + '/' + str(j['est_tokens_out']):>14} "
            f"{usd(j['gross_micro']):>12} {usd(j['fee_micro']):>12} {usd(j['net_micro']):>12}")
    out(f"Pending: {usd(w['pending_earnings_micro'])}. Clears after {w['holdback_days']} days. "
        "Test phase: never paid out.")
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
        if input(f"Remove {config.home()} (node key, settings, log)? [y/N] ").strip().lower() != "y":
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="spareflops", description="SpareFlops seller node")
    p.add_argument("--version", action="version", version=f"spareflops {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="link this machine to your account")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--key", help="account key from the website (sfb_...)")
    g.add_argument("--new-account", metavar="NAME", help="create a new account with $5 test credit")
    s.add_argument("--backend", choices=backends.BACKENDS, default="mock")
    s.add_argument("--backend-url", help="local model server, e.g. http://127.0.0.1:11434")
    s.add_argument("--backend-model", help="model tag in your backend, e.g. llama3.1:8b")
    s.add_argument("--name"); s.add_argument("--region"); s.add_argument("--hardware")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("check", help="sandbox self-test, speed test, register")
    s.add_argument("--reregister", action="store_true")
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("offer", help="set your model and prices")
    s.add_argument("--market", choices=("gpu", "ram"), default="gpu")
    s.add_argument("--model", required=True)
    s.add_argument("--in", dest="price_in", type=float, help="USD per 1M input tokens")
    s.add_argument("--out", dest="price_out", type=float, help="USD per 1M output tokens")
    s.add_argument("--hour", type=float, help="USD per reserved hour (RAM beta)")
    s.set_defaults(fn=cmd_offer)

    s = sub.add_parser("start", help="go online and serve jobs")
    s.add_argument("--poll", type=float, default=2.0, help="seconds between job checks")
    s.add_argument("--max-jobs", type=int, default=0, help="stop after N jobs (testing)")
    s.set_defaults(fn=cmd_start)

    for name, fn, h in (("status", cmd_status, "show node status"), ("pause", cmd_pause, "stop taking jobs"),
                        ("earnings", cmd_earnings, "jobs served and earnings")):
        sub.add_parser(name, help=h).set_defaults(fn=fn)
    s = sub.add_parser("logs", help="job ids and token counts (never prompt text)")
    s.add_argument("-n", type=int, default=50)
    s.set_defaults(fn=cmd_logs)
    s = sub.add_parser("uninstall", help="remove key, settings and log")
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
