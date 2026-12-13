"""The Jarvis daemon: gateway + dashboard + JSON API on 127.0.0.1."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.routing import Route

from . import config, gateway, keyhealth, launcher, registry, status, tokens, usage

STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


class LocalOnly(BaseHTTPMiddleware):
    """Refuse requests whose Host isn't loopback (blocks DNS-rebinding from web pages)."""

    async def dispatch(self, request: Request, call_next):
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        if host not in LOCAL_HOSTS:
            return PlainTextResponse("Jarvis only answers on localhost", status_code=403)
        return await call_next(request)


def _needs_header(request: Request) -> JSONResponse | None:
    # A custom header forces a CORS preflight, which Jarvis never approves, so other
    # websites open in the browser can't trigger actions.
    if request.headers.get("x-jarvis") != "1":
        return JSONResponse({"error": "missing X-Jarvis header"}, status_code=403)
    return None


async def health(_: Request):
    return JSONResponse({"ok": True})


async def dashboard(_: Request):
    return FileResponse(STATIC / "dashboard.html")


async def api_status(request: Request):
    fresh = request.query_params.get("fresh") == "1"
    data = await asyncio.to_thread(status.all_, fresh)
    return JSONResponse(data)


async def api_overview(_: Request):
    cfg = config.load()
    return JSONResponse({
        "keys": await asyncio.to_thread(keyhealth.summary),
        "aliases": cfg["aliases"],
        "tokens": tokens.names(),
        "usage": await asyncio.to_thread(usage.summary, 7),
    })


async def api_launch(request: Request):
    if (bad := _needs_header(request)):
        return bad
    try:
        entry = registry.get(request.path_params["name"])
    except KeyError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=404)
    result = await asyncio.to_thread(launcher.launch, entry, True)
    return JSONResponse(result, status_code=200 if result["ok"] else 500)


async def api_key_fix(request: Request):
    if (bad := _needs_header(request)):
        return bad
    provider = request.path_params["provider"]
    if provider not in config.PROVIDERS:
        return JSONResponse({"ok": False, "message": "unknown provider"}, status_code=404)
    kind = (keyhealth.load().get(provider, {}).get("health") or {}).get("kind") or "invalid"
    return JSONResponse(await asyncio.to_thread(keyhealth.open_fix, provider, kind))


async def api_key_check(request: Request):
    if (bad := _needs_header(request)):
        return bad
    return JSONResponse(await asyncio.to_thread(keyhealth.check_all, True))


CHECK_EVERY = 24 * 3600
log = logging.getLogger("jarvis")


async def daily_key_checks():
    """Check keys once a day by wall-clock time (asyncio's clock stops while the Mac sleeps)."""
    await asyncio.sleep(60)  # let login settle (network, Keychain unlock)
    while True:
        try:
            if time.time() - keyhealth.load().get("_last_check", 0) >= CHECK_EVERY:
                await asyncio.to_thread(keyhealth.check_all, True)
                keyhealth.mark_checked()
        except Exception:  # never let the loop die
            log.exception("key check failed")
        await asyncio.sleep(3600)


@contextlib.asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(daily_key_checks())
    try:
        yield
    finally:
        task.cancel()


def app() -> Starlette:
    routes = [
        Route("/", dashboard),
        Route("/health", health),
        Route("/api/status", api_status),
        Route("/api/overview", api_overview),
        Route("/api/launch/{name}", api_launch, methods=["POST"]),
        Route("/api/keys/check", api_key_check, methods=["POST"]),
        Route("/api/keys/{provider}/fix", api_key_fix, methods=["POST"]),
        *gateway.routes,
    ]
    return Starlette(routes=routes, middleware=[Middleware(LocalOnly)], lifespan=lifespan)


def serve() -> None:
    import uvicorn

    cfg = config.load()["server"]
    config.ensure_home()
    uvicorn.run(app(), host=cfg["host"], port=int(cfg["port"]), log_level="info")
