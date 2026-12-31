"""Calls the coordinator's Postgres functions through Supabase's REST API (/rest/v1/rpc/<fn>)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import config


class RpcError(Exception):
    def __init__(self, status: int, code: str | None, message: str, hint: str | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.hint = status, code, message, hint

    def __str__(self) -> str:
        return f"{self.message}" + (f" ({self.hint})" if self.hint else "")


class Client:
    def __init__(self, url: str | None = None, anon_key: str | None = None, timeout: float = 30):
        self.url = (url or config.coordinator_url()).rstrip("/")
        self.anon_key = anon_key or config.anon_key()
        self.timeout = timeout

    def call(self, fn: str, **args):
        body = json.dumps({k: v for k, v in args.items() if v is not None}).encode()
        req = urllib.request.Request(
            f"{self.url}/rest/v1/rpc/{fn}", data=body, method="POST",
            headers={"apikey": self.anon_key, "Content-Type": "application/json",
                     "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read() or b"{}")
            except ValueError:
                err = {}
            raise RpcError(e.code, err.get("code"), err.get("message") or f"HTTP {e.code}", err.get("hint")) from None
        except urllib.error.URLError as e:
            raise RpcError(0, "unreachable", f"Coordinator unreachable: {e.reason}") from None
