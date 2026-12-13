"""Status of every pantheon and stone app, for the dashboard, CLI and MCP server.

Pantheons follow a small contract. In order of preference Jarvis uses:
  1. `status` command from the manifest, printing JSON:
       {"last_run": ISO time, "ok": bool, "summary": str, "needs_attention": [str]}
  2. ~/.jarvis/status/<name>.json, same shape, written by the pantheon after a run
  3. `status_text` command, shown as plain text
Stone apps: whether the app is installed, and the newest file in its iCloud folder.
"""
from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import activity, config, registry, runner
from .registry import Entry

CACHE_SECONDS = 60
_cache: dict[str, tuple[float, dict]] = {}


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def _newest_file(folder: Path, limit: int = 5000) -> tuple[str, float] | None:
    best = None
    seen = 0
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if f.startswith(".") or f.endswith(".icloud"):
                continue
            seen += 1
            p = Path(root) / f
            try:
                m = p.stat().st_mtime
            except OSError:
                continue
            if best is None or m > best[1]:
                best = (str(p.relative_to(folder)), m)
            if seen >= limit:
                return best
    return best


def pantheon(e: Entry) -> dict:
    out: dict = {"name": e.name, "kind": e.kind, "description": e.description,
                 "running": runner.port_open(e.port), "url": e.url,
                 "installed": bool(e.workdir and e.workdir.exists())}
    if not out["installed"]:
        out.update(ok=None, summary=f"Folder not found: {e.workdir}")
        return out
    data = None
    if e.status:
        code, text = runner.run(e, e.status)
        try:
            data = json.loads(text) if code == 0 else None
        except ValueError:
            data = None
        if data is None:
            out.update(ok=False, summary=f"`status` failed: {text[-300:]}")
            return out
    else:
        f = config.home() / "status" / f"{e.name}.json"
        if f.exists():
            try:
                data = json.loads(f.read_text())
                data.setdefault("last_run", _iso(f.stat().st_mtime))
            except ValueError:
                data = None
    if data is not None:
        out.update(ok=data.get("ok"), last_run=data.get("last_run"), summary=data.get("summary", ""),
                   needs_attention=data.get("needs_attention") or [], contract=True)
        return out
    if e.status_text:
        code, text = runner.run(e, e.status_text)
        out.update(ok=code == 0, summary=text[:4000], contract=False)
    else:
        out.update(ok=None, summary="", contract=False)
    return out


def stone(e: Entry) -> dict:
    out: dict = {"name": e.name, "kind": e.kind, "description": e.description, "bundle_id": e.bundle_id}
    path = runner.app_path(e.bundle_id) if e.bundle_id and e.mac_app else None
    out["installed"] = bool(path)
    out["app_path"] = path
    if not e.mac_app:
        out["note"] = "iPhone and iPad only; activity arrives through the JarvisKit feed."
    elif not path and e.bundle_id:
        dbg = runner.debug_build(e.bundle_id)
        out["note"] = ("Only an Xcode Debug build exists; archive it to /Applications so Jarvis can rely on it."
                       if dbg else "Not installed on this Mac.")
    feed = activity.summary(e.name)
    if feed:
        out.update(feed)
        out["feed"] = True
    elif e.activity_dir and e.activity_dir.exists():
        # Before the app reports through JarvisKit, fall back to file times in its own iCloud folder.
        newest = _newest_file(e.activity_dir)
        if newest:
            out["last_activity"] = _iso(newest[1])
            out["last_file"] = newest[0]
    return out


def one(e: Entry, fresh: bool = False) -> dict:
    hit = _cache.get(e.name)
    if hit and not fresh and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    data = pantheon(e) if e.kind == "pantheon" else stone(e)
    data["checked"] = _iso(time.time())
    _cache[e.name] = (time.time(), data)
    return data


def all_(fresh: bool = False) -> list[dict]:
    entries = list(registry.load().values())
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(lambda e: one(e, fresh), entries))
