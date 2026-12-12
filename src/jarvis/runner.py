"""Run pantheon commands and probe the Mac (ports, installed apps)."""
from __future__ import annotations

import os
import shlex
import socket
import subprocess
from functools import lru_cache
from pathlib import Path

from .registry import Entry

# launchd starts agents with a bare PATH; add the places Ayser's tools live.
EXTRA_PATH = ["~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin"]


def env() -> dict:
    e = dict(os.environ)
    parts = [str(Path(p).expanduser()) for p in EXTRA_PATH] + e.get("PATH", "/usr/bin:/bin").split(":")
    e["PATH"] = ":".join(dict.fromkeys(parts))
    # Never hand Jarvis's own settings to a pantheon by accident.
    for k in list(e):
        if k.startswith("JARVIS_KEY_"):
            e.pop(k)
    return e


def argv(entry: Entry, template: str) -> list[str]:
    args = shlex.split(entry.command(template))
    first = args[0]
    if "/" in first and not first.startswith("/") and entry.workdir:
        args[0] = str(entry.workdir / first)
    return args


def run(entry: Entry, template: str, timeout: float = 30) -> tuple[int, str]:
    try:
        r = subprocess.run(argv(entry, template), cwd=entry.workdir, env=env(), capture_output=True,
                           text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError as e:
        return 127, f"not found: {e.filename}"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:.0f}s"
    out = r.stdout if r.returncode == 0 else (r.stdout + "\n" + r.stderr).strip()
    return r.returncode, out.strip()


def port_open(port: int | None) -> bool:
    if not port:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


@lru_cache(maxsize=64)
def app_path(bundle_id: str) -> str | None:
    """Where macOS has an app with this bundle id installed, ignoring Xcode build folders."""
    try:
        r = subprocess.run(["/usr/bin/mdfind", f"kMDItemCFBundleIdentifier == '{bundle_id}'"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    paths = [p for p in r.stdout.splitlines() if p.endswith(".app")]
    stable = [p for p in paths if "DerivedData" not in p and "/Build/" not in p]
    return (stable or [None])[0]


def debug_build(bundle_id: str) -> str | None:
    try:
        r = subprocess.run(["/usr/bin/mdfind", f"kMDItemCFBundleIdentifier == '{bundle_id}'"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    paths = [p for p in r.stdout.splitlines() if p.endswith(".app") and "DerivedData" in p]
    return max(paths, key=lambda p: Path(p).stat().st_mtime, default=None) if paths else None
