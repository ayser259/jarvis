"""The stone-app activity feed written by JarvisKit (JarvisKit/Sources/JarvisKit).

Apps write to the shared iCloud container iCloud.aysersHobbies.jarvis, which macOS keeps at
~/Library/Mobile Documents/iCloud~aysersHobbies~jarvis/Documents:

    activity/<app>/<device>-<yyyy-MM>.jsonl   one JSON object per line:
        {"v":1,"ts":"2026-12-13T01:02:03Z","app":"quartz","device":"ab12cd34",
         "platform":"iOS","event":"event.created","detail":"Lisbon","counts":{...}}
    state/<app>/<device>.json                 latest snapshot per device:
        {"lastOpened":..., "lastSynced":..., "lastEvent":..., "counts":{...}, "platform":..., "deviceName":...}
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

DEFAULT_ROOT = "~/Library/Mobile Documents/iCloud~aysersHobbies~jarvis/Documents"
SF_DATALESS = 0x40000000


def root() -> Path:
    return Path(config.load().get("activity", {}).get("dir", DEFAULT_ROOT)).expanduser()


def _readable(p: Path) -> bool:
    try:
        return not (p.stat().st_flags & SF_DATALESS)
    except (OSError, AttributeError):
        return False


def _parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _local(ts: str | None) -> str | None:
    d = _parse_ts(ts)
    return d.astimezone().replace(tzinfo=None).isoformat(timespec="seconds") if d else None


def apps() -> list[str]:
    base = root() / "activity"
    return sorted(p.name for p in base.iterdir() if p.is_dir()) if base.is_dir() else []


def events(app: str | None = None, days: int = 14, limit: int = 200) -> list[dict]:
    """Newest first, across every device."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    months = {(since + timedelta(days=d)).strftime("%Y-%m") for d in range(days + 2)}
    out: list[dict] = []
    for name in ([app] if app else apps()):
        folder = root() / "activity" / name
        if not folder.is_dir():
            continue
        for f in folder.glob("*.jsonl"):
            if f.stem[-7:] not in months:  # <device>-<yyyy-MM>
                continue
            if not _readable(f):
                continue
            try:
                lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                ts = _parse_ts(e.get("ts"))
                if ts and ts >= since:
                    e["local_time"] = _local(e.get("ts"))
                    out.append(e)
    out.sort(key=lambda e: e.get("ts", ""), reverse=True)
    return out[:limit]


def snapshots(app: str) -> list[dict]:
    folder = root() / "state" / app
    out = []
    if folder.is_dir():
        for f in folder.glob("*.json"):
            if not _readable(f):
                continue
            try:
                out.append(json.loads(f.read_text()))
            except (OSError, ValueError):
                continue
    return out


def _latest(values: list[str | None]) -> str | None:
    vals = [v for v in values if v]
    return max(vals) if vals else None


def summary(app: str, recent: int = 5) -> dict | None:
    """What the dashboard shows for one app, or None if it has never reported."""
    snaps = snapshots(app)
    evs = events(app, days=30, limit=recent)
    if not snaps and not evs:
        return None
    newest = max(snaps, key=lambda s: s.get("updated", ""), default={})
    return {
        "last_activity": _local(_latest([s.get("lastEventAt") for s in snaps] + [e.get("ts") for e in evs[:1]])),
        "last_opened": _local(_latest([s.get("lastOpened") for s in snaps])),
        "last_synced": _local(_latest([s.get("lastSynced") for s in snaps])),
        "counts": newest.get("counts") or {},
        "devices": [{"platform": s.get("platform"), "name": s.get("deviceName"),
                     "last_opened": _local(s.get("lastOpened")), "version": s.get("appVersion")}
                    for s in sorted(snaps, key=lambda s: s.get("lastOpened") or "", reverse=True)],
        "recent": [{"event": e.get("event"), "detail": e.get("detail"), "counts": e.get("counts"),
                    "platform": e.get("platform"), "time": e.get("local_time")} for e in evs],
    }
