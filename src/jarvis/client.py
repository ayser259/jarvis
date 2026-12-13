"""The shared `jarvis` client library for pantheons. Standard library only.

    from jarvis.client import Jarvis
    j = Jarvis("heimdall")                 # token from JARVIS_TOKEN
    text = j.complete("Summarise this ...", model="fast")
    raw = j.messages(model="smart", max_tokens=500, messages=[...])   # Anthropic shape
    raw = j.chat(model="gpt-4o-mini", messages=[...])                 # OpenAI shape

When the gateway is up, calls go through it (per-pantheon logging, limits, central
model switching). When it isn't, the library reads the provider key straight from the
Keychain and calls the provider itself, applying the same aliases and still logging
usage locally, so a pantheon keeps working if the daemon is down.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from . import config, keystore, usage

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
OPENAI_URLS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/chat/completions",  # Anthropic's OpenAI-compatible endpoint
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
}
ANTHROPIC_VERSION = "2023-06-01"


class JarvisError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _post(url: str, headers: dict, body: dict, timeout: float) -> tuple[int, dict]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        raise JarvisError(f"HTTP {e.code}: {detail}", e.code) from None


class Jarvis:
    def __init__(self, pantheon: str | None = None, token: str | None = None, url: str | None = None,
                 timeout: float = 120, fallback: bool = True):
        self.pantheon = pantheon or os.environ.get("JARVIS_PANTHEON") or "unknown"
        self.token = token or os.environ.get("JARVIS_TOKEN")
        self.url = (url or config.gateway_url()).rstrip("/")
        self.timeout = timeout
        self.fallback = fallback

    # -- public API -------------------------------------------------------------------
    def messages(self, **body) -> dict:
        """Anthropic Messages API. `model` may be an alias such as "fast"."""
        return self._call("anthropic", body)

    def chat(self, **body) -> dict:
        """OpenAI Chat Completions API. Claude and Gemini models work here too."""
        return self._call("openai", body)

    def complete(self, prompt: str, model: str = "fast", system: str | None = None,
                 max_tokens: int = 1024) -> str:
        body: dict = {"model": model, "max_tokens": max_tokens,
                      "messages": [{"role": "user", "content": prompt}]}
        if system:
            body["system"] = system
        cfg = config.load()
        if config.provider_for(config.resolve_model(cfg, self.pantheon, model)) == "anthropic":
            out = self.messages(**body)
            return "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
        if system:
            body.pop("system")
            body["messages"].insert(0, {"role": "system", "content": system})
        out = self.chat(**body)
        return out["choices"][0]["message"]["content"]

    def gateway_up(self) -> bool:
        try:
            with urllib.request.urlopen(self.url + "/health", timeout=1.5) as r:
                return r.status == 200
        except (urllib.error.URLError, OSError):
            return False

    # -- internals --------------------------------------------------------------------
    def _call(self, api: str, body: dict) -> dict:
        if body.get("stream"):
            raise JarvisError("The client library doesn't stream; call the gateway with an SDK for that.")
        if self.token:
            path = "/anthropic/v1/messages" if api == "anthropic" else "/openai/v1/chat/completions"
            try:
                return _post(self.url + path, {"authorization": f"Bearer {self.token}"}, body, self.timeout)[1]
            except urllib.error.URLError:
                if not self.fallback:
                    raise JarvisError("Jarvis gateway is not running") from None
        elif not self.fallback:
            raise JarvisError("No JARVIS_TOKEN set")
        return self._direct(api, body)

    def _direct(self, api: str, body: dict) -> dict:
        cfg = config.load()
        body = dict(body)
        body["model"] = config.resolve_model(cfg, self.pantheon, body.get("model"))
        provider = config.provider_for(body["model"])
        from . import keyhealth
        try:
            key = keystore.get(provider)
        except keystore.KeyMissing:
            raise JarvisError(keyhealth.on_failure(provider, "missing"), 503) from None
        if api == "anthropic":
            if provider != "anthropic":
                raise JarvisError(f"{body['model']} is not an Anthropic model; use chat() instead")
            url, headers = ANTHROPIC_URL, {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
        else:
            url, headers = OPENAI_URLS[provider], {"authorization": f"Bearer {key}"}
        start = time.monotonic()
        status, out = 0, {}
        try:
            status, out = _post(url, headers, body, self.timeout)
            return out
        except JarvisError as e:
            status = e.status or 0
            kind = keyhealth.classify(status, str(e))
            if kind:
                raise JarvisError(keyhealth.on_failure(provider, kind), status) from None
            raise
        finally:
            u = out.get("usage") or {}
            usage.record(self.pantheon, provider, body["model"],
                         u.get("input_tokens", u.get("prompt_tokens", 0)),
                         u.get("output_tokens", u.get("completion_tokens", 0)),
                         status, int((time.monotonic() - start) * 1000), via="direct")
