"""Model backends. Only the seller's own machine is allowed: a backend URL must be loopback.

Refusing remote URLs is what stops a "node" from quietly proxying someone's AI account
(Claude, ChatGPT, an API key) and sharing it out, which SpareFlops never allows: only
hardware people own is shared.
"""
from __future__ import annotations

import ipaddress
import json
import math
import urllib.request
from urllib.parse import urlparse

from . import runner, sandbox

BACKENDS = ("mock", "ollama", "llamacpp")
DEFAULT_URLS = {"ollama": "http://127.0.0.1:11434", "llamacpp": "http://127.0.0.1:8080"}
# SpareFlops model id -> Ollama tag. Sellers can override with --backend-model.
OLLAMA_TAGS = {
    "llama-3.1-8b": "llama3.1:8b", "qwen-2.5-14b": "qwen2.5:14b",
    "mistral-small-24b": "mistral-small:24b", "deepseek-r1-32b": "deepseek-r1:32b",
    "llama-3.3-70b": "llama3.3:70b", "qwen-2.5-72b": "qwen2.5:72b", "deepseek-r1-70b": "deepseek-r1:70b",
}


class RemoteBackendRefused(ValueError):
    pass


def check_local_url(url: str) -> str:
    """Return the URL if it points at this machine, else raise RemoteBackendRefused."""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise RemoteBackendRefused(f"{url!r} is not an http(s) URL")
    host = p.hostname
    if host == "localhost":
        return url
    try:
        if ipaddress.ip_address(host).is_loopback:
            return url
    except ValueError:
        pass
    raise RemoteBackendRefused(
        f"Refused backend {url!r}: SpareFlops only serves models running on this machine "
        "(localhost / 127.0.0.1 / ::1). Remote APIs and AI accounts can't be shared through SpareFlops.")


def _post(url: str, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class MockBackend:
    """Deterministic echo. No model runs; every reply says so."""
    name = "mock"

    def __init__(self, use_sandbox: bool):
        self.use_sandbox = use_sandbox

    def generate(self, model: str, prompt: str, max_output_tokens: int, timeout: float = 240) -> dict:
        if self.use_sandbox:
            return sandbox.run_mock(prompt, max_output_tokens, timeout=timeout)
        return runner.mock_reply(prompt, max_output_tokens)


class OllamaBackend:
    name = "ollama"

    def __init__(self, url: str, model_tag: str | None = None):
        self.url = check_local_url(url).rstrip("/")
        self.model_tag = model_tag

    def generate(self, model: str, prompt: str, max_output_tokens: int, timeout: float = 240) -> dict:
        tag = self.model_tag or OLLAMA_TAGS.get(model, model)
        r = _post(f"{self.url}/api/generate", {"model": tag, "prompt": prompt, "stream": False,
                                               "options": {"num_predict": max_output_tokens}}, timeout)
        text = r.get("response", "")
        return {"text": text, "tokens_in": r.get("prompt_eval_count") or math.ceil(len(prompt) / 4),
                "tokens_out": r.get("eval_count") or math.ceil(len(text) / 4)}


class LlamaCppBackend:
    name = "llamacpp"

    def __init__(self, url: str, model_tag: str | None = None):
        self.url = check_local_url(url).rstrip("/")
        self.model_tag = model_tag

    def generate(self, model: str, prompt: str, max_output_tokens: int, timeout: float = 240) -> dict:
        r = _post(f"{self.url}/v1/chat/completions", {
            "model": self.model_tag or model, "max_tokens": max_output_tokens,
            "messages": [{"role": "user", "content": prompt}]}, timeout)
        text = r["choices"][0]["message"]["content"] or ""
        u = r.get("usage") or {}
        return {"text": text, "tokens_in": u.get("prompt_tokens") or math.ceil(len(prompt) / 4),
                "tokens_out": u.get("completion_tokens") or math.ceil(len(text) / 4)}


def make(cfg: dict):
    kind = cfg.get("backend", "mock")
    if kind == "mock":
        return MockBackend(use_sandbox=bool(cfg.get("sandbox_verified")))
    if kind == "ollama":
        return OllamaBackend(cfg.get("backend_url") or DEFAULT_URLS["ollama"], cfg.get("backend_model"))
    if kind == "llamacpp":
        return LlamaCppBackend(cfg.get("backend_url") or DEFAULT_URLS["llamacpp"], cfg.get("backend_model"))
    raise ValueError(f"Unknown backend {kind!r}; choose one of {', '.join(BACKENDS)}")
