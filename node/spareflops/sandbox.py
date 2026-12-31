"""Linux sandbox for jobs: a fresh user + mount + network namespace via `unshare`.

What "sandbox verified" means in v1, and nothing more:
  * the job process has no network at all (new network namespace, loopback down), and
  * the seller's home directory is hidden behind an empty tmpfs inside the job's mount namespace.
`probe()` checks both by actually trying, and reports what it saw.
"""
from __future__ import annotations

import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

RUNNER = Path(__file__).with_name("runner.py")
UNSHARE_ARGS = ["--user", "--map-root-user", "--mount", "--net"]


def real_home() -> str:
    return os.path.realpath(os.path.expanduser("~"))


def supported() -> tuple[bool, str]:
    if platform.system() != "Linux":
        return False, f"{platform.system()} is not supported for the sandbox in v1 (Linux only)"
    if not shutil.which("unshare"):
        return False, "`unshare` not found (install util-linux)"
    return True, "ok"


def _run(mode: str, payload: dict, timeout: float) -> dict:
    cmd = [shutil.which("unshare"), *UNSHARE_ARGS, sys.executable, "-I", str(RUNNER), mode]
    p = subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0 and not p.stdout.strip():
        raise RuntimeError(p.stderr.strip() or f"sandbox exited with {p.returncode}")
    return json.loads(p.stdout.strip().splitlines()[-1])


def probe(coordinator_url: str) -> dict:
    ok, why = supported()
    result = {"platform": platform.system(), "supported": ok, "home_hidden": False,
              "network_blocked": False, "verified": False, "errors": [] if ok else [why]}
    if not ok:
        return result
    home = real_home()
    sentinel = Path(home) / f".spareflops-probe-{secrets.token_hex(4)}"
    try:
        sentinel.write_text("if a job can read this, the sandbox failed\n")
        host = urlparse(coordinator_url).hostname or "1.1.1.1"
        port = urlparse(coordinator_url).port or (443 if coordinator_url.startswith("https") else 80)
        targets = [[host, port], ["1.1.1.1", 443]]
        out = _run("probe", {"home": home, "sentinel": str(sentinel), "targets": targets}, timeout=30)
    except Exception as e:  # unshare refused (e.g. user namespaces disabled)
        result["errors"].append(str(e))
        return result
    finally:
        sentinel.unlink(missing_ok=True)
    result.update(home_hidden=bool(out.get("home_hidden")), network_blocked=bool(out.get("network_blocked")))
    result["errors"] += out.get("errors", [])
    result["verified"] = result["home_hidden"] and result["network_blocked"]
    return result


def run_mock(prompt: str, max_output_tokens: int, timeout: float = 60) -> dict:
    out = _run("mock", {"home": real_home(), "prompt": prompt, "max_output_tokens": max_output_tokens}, timeout)
    if "error" in out:
        raise RuntimeError(out["error"])
    return out
