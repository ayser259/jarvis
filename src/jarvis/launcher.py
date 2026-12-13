"""Launch pantheons (start their local server, open the page) and stone apps."""
from __future__ import annotations

import subprocess
import time

from . import config, runner
from .registry import Entry


def launch(e: Entry, open_browser: bool = True) -> dict:
    if e.kind == "stone":
        if not e.bundle_id:
            return {"ok": False, "message": f"{e.name} has no bundle id"}
        if not e.mac_app:
            return {"ok": False, "message": f"{e.name} is an iPhone/iPad app; there's nothing to open on the Mac"}
        path = runner.app_path(e.bundle_id) or runner.debug_build(e.bundle_id)
        if not path:
            return {"ok": False, "message": f"{e.name} isn't installed on this Mac"}
        r = subprocess.run(["/usr/bin/open", path], capture_output=True, text=True)
        return {"ok": r.returncode == 0, "message": r.stderr.strip() or f"Opened {e.name}"}

    if runner.port_open(e.port):
        if open_browser and e.url:
            subprocess.run(["/usr/bin/open", e.url])
        return {"ok": True, "message": f"{e.name} is already running", "url": e.url}
    if not e.launch:
        return {"ok": False, "message": f"{e.name} has no launch command"}

    log = config.ensure_home() / "logs" / f"{e.name}.log"
    with log.open("ab") as fh:
        try:
            subprocess.Popen(runner.argv(e, e.launch), cwd=e.workdir, env=runner.env(), stdout=fh,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        except FileNotFoundError as err:
            return {"ok": False, "message": f"Couldn't start {e.name}: {err.filename} not found"}
    if not e.port:
        return {"ok": True, "message": f"Started {e.name}"}
    for _ in range(40):
        if runner.port_open(e.port):
            if open_browser:
                subprocess.run(["/usr/bin/open", e.url])
            return {"ok": True, "message": f"Started {e.name}", "url": e.url}
        time.sleep(0.25)
    return {"ok": False, "message": f"{e.name} didn't open port {e.port} within 10s; see {log}"}
