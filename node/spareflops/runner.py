"""Runs INSIDE the sandbox. Standard library only; started with `python3 -I`.

The parent starts it as:  unshare --user --map-root-user --mount --net python3 -I runner.py <mode>
so it already has no network (fresh network namespace, loopback down) and a private
mount table. Before touching any job data it mounts an empty tmpfs over the seller's
home directory, so nothing under ~ is visible.

Modes (JSON on stdin, JSON on stdout):
  probe  {"home": "...", "sentinel": "...", "targets": [["host", port], ...]}
  mock   {"home": "...", "prompt": "...", "max_output_tokens": N}
"""
import ctypes
import ctypes.util
import json
import math
import os
import socket
import sys


def hide_home(home: str) -> str | None:
    libc = ctypes.CDLL(ctypes.util.find_library("c") or None, use_errno=True)
    rc = libc.mount(b"none", home.encode(), b"tmpfs", 0, b"size=1m,mode=700")
    if rc != 0:
        return os.strerror(ctypes.get_errno())
    return None


def mock_reply(prompt: str, max_output_tokens: int) -> dict:
    words = prompt.split()
    text = (f"Mock reply: no model ran. The prompt had {len(prompt)} characters "
            f"and {len(words)} words. It began: " + " ".join(words[:40]))
    text = text[: max_output_tokens * 4]
    return {"text": text,
            "tokens_in": math.ceil(len(prompt) / 4),
            "tokens_out": math.ceil(len(text) / 4)}


def main() -> int:
    mode = sys.argv[1]
    req = json.loads(sys.stdin.read())
    err = hide_home(req["home"])
    if mode == "probe":
        out = {"home_hidden": False, "network_blocked": True, "errors": []}
        if err:
            out["errors"].append(f"could not hide home: {err}")
        else:
            try:
                listing = os.listdir(req["home"])
                out["home_hidden"] = not os.path.exists(req["sentinel"]) and listing == []
            except OSError as e:
                out["home_hidden"] = True
                out["errors"].append(str(e))
        for host, port in req["targets"]:
            try:
                socket.create_connection((host, port), timeout=3).close()
                out["network_blocked"] = False
                out["errors"].append(f"reached {host}:{port}")
            except OSError:
                pass
        print(json.dumps(out))
        return 0
    if mode == "mock":
        if err:
            print(json.dumps({"error": f"could not hide home: {err}"}))
            return 1
        print(json.dumps(mock_reply(req["prompt"], int(req["max_output_tokens"]))))
        return 0
    print(json.dumps({"error": f"unknown mode {mode}"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
