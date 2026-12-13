"""LLM gateway: Anthropic Messages and OpenAI Chat Completions passthrough.

    POST /anthropic/v1/messages            -> api.anthropic.com
    POST /anthropic/v1/messages/count_tokens
    POST /openai/v1/chat/completions       -> OpenAI, or Anthropic / Gemini's
                                              OpenAI-compatible endpoints by model name

Callers authenticate with a Jarvis token (x-api-key or Authorization: Bearer), never
a provider key. Jarvis checks the token, applies the pantheon's model override and the
alias table, enforces daily limits, swaps in the real key from the Keychain, streams the
response back, and logs token usage per pantheon.
"""
from __future__ import annotations

import asyncio
import json
import time

import httpx
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

from . import config, keyhealth, keystore, tokens, usage
from .client import ANTHROPIC_VERSION, OPENAI_URLS

ANTHROPIC_BASE = "https://api.anthropic.com/v1"
PASS_HEADERS = ("anthropic-version", "anthropic-beta")

_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10))
    return _client


def _error(api: str, status: int, message: str) -> JSONResponse:
    if api == "anthropic":
        body = {"type": "error", "error": {"type": "jarvis_error", "message": message}}
    else:
        body = {"error": {"message": message, "type": "jarvis_error", "code": status}}
    return JSONResponse(body, status_code=status)


def _token(request: Request) -> str | None:
    if request.headers.get("x-api-key"):
        return request.headers["x-api-key"]
    auth = request.headers.get("authorization", "")
    return auth[7:] if auth.lower().startswith("bearer ") else None


class UsageSniffer:
    """Pull token counts out of a JSON body or an SSE stream as it passes through."""

    def __init__(self):
        self.input = 0
        self.output = 0
        self._buf = b""

    def take(self, obj: dict) -> None:
        if not isinstance(obj, dict):
            return
        if obj.get("type") == "message_start":
            obj = obj.get("message", {})
        u = obj.get("usage") or {}
        if not isinstance(u, dict):
            return
        self.input = max(self.input, int(u.get("input_tokens") or u.get("prompt_tokens") or 0)
                         + int(u.get("cache_read_input_tokens") or 0)
                         + int(u.get("cache_creation_input_tokens") or 0))
        self.output = max(self.output, int(u.get("output_tokens") or u.get("completion_tokens") or 0))

    def feed(self, chunk: bytes) -> None:
        self._buf += chunk
        *lines, self._buf = self._buf.split(b"\n")
        for line in lines:
            line = line.strip()
            if line.startswith(b"data:"):
                data = line[5:].strip()
                if data and data != b"[DONE]":
                    try:
                        self.take(json.loads(data))
                    except ValueError:
                        pass


async def _forward(request: Request, api: str, upstream_path: str | None = None) -> Response:
    pantheon = tokens.lookup(_token(request))
    if not pantheon:
        return _error(api, 401, "Unknown Jarvis token. Issue one with: jarvis token issue <pantheon>")
    try:
        body = json.loads(await request.body() or b"{}")
    except ValueError:
        return _error(api, 400, "Body must be JSON")

    cfg = config.load()
    model = config.resolve_model(cfg, pantheon, body.get("model"))
    body["model"] = model
    provider = config.provider_for(model)

    limits = config.pantheon_settings(cfg, pantheon)
    reqs, toks = usage.today(pantheon)
    if limits.get("daily_requests") and reqs >= limits["daily_requests"]:
        return _error(api, 429, f"{pantheon} hit its daily request limit ({limits['daily_requests']})")
    if limits.get("daily_tokens") and toks >= limits["daily_tokens"]:
        return _error(api, 429, f"{pantheon} hit its daily token limit ({limits['daily_tokens']})")

    try:
        key = keystore.get(provider)
    except keystore.KeyMissing:
        return _error(api, 503, await asyncio.to_thread(keyhealth.on_failure, provider, "missing"))

    if api == "anthropic":
        if provider != "anthropic":
            return _error(api, 400, f"{model} is not an Anthropic model; use /openai/v1/chat/completions")
        url = ANTHROPIC_BASE + (upstream_path or "/messages")
        headers = {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
        for h in PASS_HEADERS:
            if request.headers.get(h):
                headers[h] = request.headers[h]
    else:
        url = OPENAI_URLS[provider]
        headers = {"authorization": f"Bearer {key}"}
        if body.get("stream") and provider == "openai":
            body.setdefault("stream_options", {"include_usage": True})
    headers["content-type"] = "application/json"

    start = time.monotonic()
    sniff = UsageSniffer()
    upstream_req = client().build_request("POST", url, headers=headers, content=json.dumps(body).encode())
    try:
        upstream = await client().send(upstream_req, stream=True)
    except httpx.HTTPError as e:
        usage.record(pantheon, provider, model, status=502, ms=int((time.monotonic() - start) * 1000))
        return _error(api, 502, f"Could not reach {provider}: {e.__class__.__name__}")

    def log():
        if upstream_path and upstream_path != "/messages":
            return  # count_tokens etc. aren't model calls
        usage.record(pantheon, provider, model, sniff.input, sniff.output, upstream.status_code,
                     int((time.monotonic() - start) * 1000))

    if upstream.status_code >= 400:
        raw = await upstream.aread()
        await upstream.aclose()
        log()
        kind = keyhealth.classify(upstream.status_code, raw.decode(errors="replace"))
        if kind:
            msg = await asyncio.to_thread(keyhealth.on_failure, provider, kind)
            return _error(api, upstream.status_code, msg)
        return Response(raw, status_code=upstream.status_code,
                        headers={"content-type": upstream.headers.get("content-type", "application/json")})
    await asyncio.to_thread(keyhealth.on_success, provider)

    out_headers = {"content-type": upstream.headers.get("content-type", "application/json"),
                   "x-jarvis-model": model, "x-jarvis-pantheon": pantheon}

    if body.get("stream"):
        async def relay():
            try:
                async for chunk in upstream.aiter_raw():
                    sniff.feed(chunk)
                    yield chunk
            finally:
                await upstream.aclose()
                log()
        return StreamingResponse(relay(), status_code=upstream.status_code, headers=out_headers)

    raw = await upstream.aread()
    await upstream.aclose()
    try:
        sniff.take(json.loads(raw))
    except ValueError:
        pass
    log()
    return Response(raw, status_code=upstream.status_code, headers=out_headers)


async def anthropic_messages(request: Request) -> Response:
    return await _forward(request, "anthropic", "/messages")


async def anthropic_count_tokens(request: Request) -> Response:
    return await _forward(request, "anthropic", "/messages/count_tokens")


async def openai_chat(request: Request) -> Response:
    return await _forward(request, "openai")


async def openai_models(request: Request) -> Response:
    if not tokens.lookup(_token(request)):
        return _error("openai", 401, "Unknown Jarvis token")
    cfg = config.load()
    ids = sorted(set(cfg["aliases"]) | set(cfg["aliases"].values()))
    return JSONResponse({"object": "list", "data": [{"id": i, "object": "model", "owned_by": "jarvis"} for i in ids]})


routes = [
    Route("/anthropic/v1/messages", anthropic_messages, methods=["POST"]),
    Route("/anthropic/v1/messages/count_tokens", anthropic_count_tokens, methods=["POST"]),
    Route("/openai/v1/chat/completions", openai_chat, methods=["POST"]),
    Route("/openai/v1/models", openai_models, methods=["GET"]),
]
