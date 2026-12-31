"""Where the node keeps its settings and secrets: ~/.spareflops (or $SPAREFLOPS_HOME)."""
from __future__ import annotations

import json
import os
from pathlib import Path

# The publishable key is meant to ship in clients; it only lets callers reach the RPCs.
DEFAULT_URL = "https://mxmcqczkvciotfknrpab.supabase.co"
DEFAULT_ANON_KEY = "sb_publishable_Ubl1pFNlUXRsuDtKfiREnw_hM--7gvl"


def home() -> Path:
    return Path(os.environ.get("SPAREFLOPS_HOME") or Path.home() / ".spareflops")


def coordinator_url() -> str:
    return os.environ.get("SPAREFLOPS_URL") or DEFAULT_URL


def anon_key() -> str:
    return os.environ.get("SPAREFLOPS_ANON_KEY") or DEFAULT_ANON_KEY


def config_path() -> Path:
    return home() / "config.json"


def log_path() -> Path:
    return home() / "node.log"


def load() -> dict:
    p = config_path()
    if not p.exists():
        return {}
    return json.loads(p.read_text())


def save(cfg: dict) -> None:
    h = home()
    h.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(h, 0o700)
    p = config_path()
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, p)
    os.chmod(p, 0o600)
