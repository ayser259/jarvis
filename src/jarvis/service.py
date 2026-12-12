"""launchd agent: start the daemon at login and restart it if it crashes."""
from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from . import config
from .runner import EXTRA_PATH

LABEL = "local.jarvis.daemon"


def plist_path() -> Path:
    return Path("~/Library/LaunchAgents").expanduser() / f"{LABEL}.plist"


def _jarvis_bin() -> str:
    found = shutil.which("jarvis")
    if found:
        return found
    return str(Path(sys.executable).parent / "jarvis")


def plist() -> dict:
    logs = config.ensure_home() / "logs"
    path = ":".join([str(Path(p).expanduser()) for p in EXTRA_PATH] + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    env = {"PATH": path}
    if os.environ.get("JARVIS_HOME"):
        env["JARVIS_HOME"] = os.environ["JARVIS_HOME"]
    return {
        "Label": LABEL,
        "ProgramArguments": [_jarvis_bin(), "serve"],
        "RunAtLoad": True,
        "KeepAlive": True,          # restart whenever it exits
        "ThrottleInterval": 10,     # but not more than once every 10s
        "ProcessType": "Background",
        "EnvironmentVariables": env,
        "StandardOutPath": str(logs / "daemon.log"),
        "StandardErrorPath": str(logs / "daemon.log"),
        "WorkingDirectory": str(config.home()),
    }


def _domain() -> str:
    return f"gui/{os.getuid()}"


def install() -> str:
    p = plist_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        subprocess.run(["launchctl", "bootout", f"{_domain()}/{LABEL}"], capture_output=True)
    with p.open("wb") as f:
        plistlib.dump(plist(), f)
    r = subprocess.run(["launchctl", "bootstrap", _domain(), str(p)], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"launchctl bootstrap failed: {r.stderr.strip()}")
    return str(p)


def uninstall() -> bool:
    p = plist_path()
    subprocess.run(["launchctl", "bootout", f"{_domain()}/{LABEL}"], capture_output=True)
    if p.exists():
        p.unlink()
        return True
    return False


def restart() -> None:
    subprocess.run(["launchctl", "kickstart", "-k", f"{_domain()}/{LABEL}"], check=True)


def state() -> str:
    r = subprocess.run(["launchctl", "print", f"{_domain()}/{LABEL}"], capture_output=True, text=True)
    if r.returncode != 0:
        return "not installed"
    for line in r.stdout.splitlines():
        line = line.strip()
        if line.startswith("state ="):
            return line.split("=", 1)[1].strip()
    return "loaded"
