"""Local stand-in for Supabase, for tests and offline development.

* Starts a throwaway Postgres cluster (initdb into a temp dir, unix socket only).
* Creates the `anon` and `authenticated` roles Supabase has, then applies
  supabase/migrations/0001_init.sql unchanged.
* Serves POST /rest/v1/rpc/<fn> with a JSON body, like PostgREST: each call runs
  as the `anon` role with `request.headers` set, so table/function grants are exercised exactly as on Supabase.

Run by hand:  python3 tests/localstack.py      (prints SPAREFLOPS_URL to export)
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psycopg

REPO = Path(__file__).resolve().parent.parent
MIGRATION = REPO / "supabase" / "migrations" / "0001_init.sql"
LOCAL_ANON_KEY = "sb_publishable_local_test_key"
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _pg_bin(name: str) -> str:
    found = sorted(glob.glob(f"/usr/lib/postgresql/*/bin/{name}"))
    if found:
        return found[-1]
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"Postgres binary {name!r} not found")
    return path


class LocalPostgres:
    def __init__(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="sf-pg-")
        self.data = os.path.join(self.dir, "data")
        self.port = _free_port()
        self._as_postgres = os.geteuid() == 0
        if self._as_postgres:
            shutil.chown(self.dir, "postgres", "postgres")

    def _run(self, *args: str) -> None:
        cmd = list(args)
        if self._as_postgres:
            cmd = ["runuser", "-u", "postgres", "--"] + cmd
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    def start(self) -> "LocalPostgres":
        self._run(_pg_bin("initdb"), "-D", self.data, "-U", "postgres", "--auth=trust", "-E", "UTF8")
        self._run(_pg_bin("pg_ctl"), "-D", self.data, "-w", "-l", os.path.join(self.dir, "log"),
                  "-o", f"-p {self.port} -k {self.dir} -c listen_addresses=''", "start")
        return self

    def conninfo(self) -> str:
        return f"host={self.dir} port={self.port} user=postgres dbname=postgres"

    def connect(self) -> psycopg.Connection:
        return psycopg.connect(self.conninfo(), autocommit=True)

    def apply_migration(self) -> None:
        with self.connect() as c:
            c.execute("""
              do $$ begin
                if not exists (select 1 from pg_roles where rolname='anon') then create role anon nologin; end if;
                if not exists (select 1 from pg_roles where rolname='authenticated') then create role authenticated nologin; end if;
              end $$;""")
            for m in sorted(MIGRATION.parent.glob("*.sql")):
                c.execute(m.read_text())

    def stop(self) -> None:
        try:
            self._run(_pg_bin("pg_ctl"), "-D", self.data, "-m", "immediate", "stop")
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)


class RpcShim:
    """Minimal PostgREST look-alike: POST /rest/v1/rpc/<fn> with named JSON args."""

    def __init__(self, pg: LocalPostgres, anon_key: str = LOCAL_ANON_KEY) -> None:
        self.pg = pg
        self.anon_key = anon_key
        self.port = _free_port()
        self._sigs: dict[str, dict[str, str]] = {}
        self._lock = threading.Lock()
        shim = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def _send(self, code: int, body) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.headers.get("apikey") != shim.anon_key:
                    return self._send(401, {"message": "Invalid API key"})
                m = re.fullmatch(r"/rest/v1/rpc/([a-z_][a-z0-9_]*)", self.path)
                if not m:
                    return self._send(404, {"message": "not found"})
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    args = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(args, dict):
                        raise ValueError("body must be a JSON object")
                except Exception as e:
                    return self._send(400, {"code": "PGRST102", "message": str(e)})
                headers = {k.lower(): v for k, v in self.headers.items()}
                code, body = shim.call(m.group(1), args, headers)
                self._send(code, body)

        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _signature(self, conn, fn: str) -> dict[str, str] | None:
        with self._lock:
            if fn in self._sigs:
                return self._sigs[fn]
        row = conn.execute("""
            select coalesce(p.proargnames, '{}'), array(select format_type(t, null) from unnest(p.proargtypes) t)
              from pg_proc p join pg_namespace n on n.oid = p.pronamespace
             where n.nspname = 'public' and p.proname = %s""", (fn,)).fetchone()
        if not row:
            return None
        sig = dict(zip(row[0], row[1]))
        with self._lock:
            self._sigs[fn] = sig
        return sig

    def call(self, fn: str, args: dict, headers: dict | None = None) -> tuple[int, object]:
        with psycopg.connect(self.pg.conninfo()) as conn:
            sig = self._signature(conn, fn)
            if sig is None:
                return 404, {"code": "PGRST202", "message": f"Could not find the function public.{fn}"}
            parts, values = [], []
            for name, value in args.items():
                if not _IDENT.match(name) or name not in sig:
                    return 404, {"code": "PGRST202", "message": f"public.{fn} has no parameter {name}"}
                if value is None:
                    parts.append(f"{name} => null::{sig[name]}")
                    continue
                if sig[name] in ("jsonb", "json"):
                    v = json.dumps(value)
                elif isinstance(value, bool):
                    v = "true" if value else "false"
                elif isinstance(value, (dict, list)):
                    v = json.dumps(value)
                else:
                    v = str(value)
                parts.append(f"{name} => %s::{sig[name]}")
                values.append(v)
            try:
                with conn.transaction():
                    # PostgREST exposes the request headers to SQL as a JSON GUC.
                    conn.execute("select set_config('request.headers', %s, true)",
                                 (json.dumps(headers or {}),))
                    conn.execute("set local role anon")
                    row = conn.execute(f"select public.{fn}({', '.join(parts)})", values).fetchone()
                return 200, row[0]
            except psycopg.Error as e:
                diag = e.diag
                return 400, {"code": diag.sqlstate, "message": diag.message_primary,
                             "details": diag.message_detail, "hint": diag.message_hint}

    def start(self) -> "RpcShim":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


if __name__ == "__main__":
    pg = LocalPostgres().start()
    pg.apply_migration()
    shim = RpcShim(pg).start()
    print(f"export SPAREFLOPS_URL={shim.url}")
    print(f"export SPAREFLOPS_ANON_KEY={LOCAL_ANON_KEY}")
    print("Ctrl-C to stop.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        shim.stop()
        pg.stop()
