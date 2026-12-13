"""Provider key health: expiry dates, checks, clear errors, alerts and the "help me fix it" flow.

State lives in ~/.jarvis/keys.json (never the keys themselves):
    {"anthropic": {"expires": "2027-06-01", "set_at": ..., "health": {"ok": false, "kind": "invalid", ...}},
     "_alerts": {"anthropic:invalid": <last alert unix time>}}

Problem kinds: missing, invalid (401/403), billing (out of credit / quota), expiring
(within 14 days), expired, unreachable (network), error (anything else).

When a key fails, Jarvis posts a macOS notification, appends to a note in the vault's
Claude/ folder, and asks in a dialog whether you want help. "Help me fix it" opens the
provider's key (or billing) page in the browser and a Terminal window already running
`jarvis keys set <provider>`. Each problem alerts at most once every 12 hours.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

from . import config, keystore

WARN_DAYS = 14
ALERT_EVERY = 12 * 3600
KEY_KINDS = {"missing", "invalid", "expired", "expiring"}

NAMES = {"anthropic": "Anthropic", "openai": "OpenAI", "gemini": "Gemini"}
KEY_PAGES = {
    "anthropic": "https://console.anthropic.com/settings/keys",
    "openai": "https://platform.openai.com/api-keys",
    "gemini": "https://aistudio.google.com/apikey",
}
BILLING_PAGES = {
    "anthropic": "https://console.anthropic.com/settings/billing",
    "openai": "https://platform.openai.com/settings/organization/billing/overview",
    "gemini": "https://aistudio.google.com/apikey",
}
# Listing models validates a key without spending tokens.
CHECKS = {
    "anthropic": ("https://api.anthropic.com/v1/models?limit=1",
                  lambda k: {"x-api-key": k, "anthropic-version": "2023-06-01"}),
    "openai": ("https://api.openai.com/v1/models", lambda k: {"authorization": f"Bearer {k}"}),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/models",
               lambda k: {"authorization": f"Bearer {k}"}),
}
BILLING_HINTS = ("credit balance", "insufficient_quota", "billing", "exceeded your current quota")

_lock = threading.Lock()
_dialog_open: set[str] = set()


# -- state ------------------------------------------------------------------------------
def _path() -> Path:
    return config.home() / "keys.json"


def load() -> dict:
    p = _path()
    try:
        return json.loads(p.read_text()) if p.exists() else {}
    except ValueError:
        return {}


def _save(data: dict) -> None:
    config.ensure_home()
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(_path())


def _update(provider: str, **fields) -> dict:
    with _lock:
        data = load()
        data.setdefault(provider, {}).update(fields)
        _save(data)
        return data[provider]


def set_expiry(provider: str, expires: str | None) -> None:
    if expires:
        date.fromisoformat(expires)  # validates YYYY-MM-DD
    _update(provider, expires=expires)


def key_saved(provider: str, expires: str | None = None) -> None:
    fields = {"set_at": datetime.now().isoformat(timespec="seconds")}
    if expires is not None:
        date.fromisoformat(expires)
        fields["expires"] = expires
    _update(provider, **fields)
    with _lock:  # a new key deserves fresh alerts
        data = load()
        data["_alerts"] = {k: v for k, v in data.get("_alerts", {}).items() if not k.startswith(provider + ":")}
        _save(data)


def days_left(provider: str, today: date | None = None) -> int | None:
    exp = load().get(provider, {}).get("expires")
    if not exp:
        return None
    return (date.fromisoformat(exp) - (today or date.today())).days


# -- classifying failures -----------------------------------------------------------------
def classify(status: int, body: str = "") -> str | None:
    """Which key problem an upstream error means, or None if it isn't a key problem."""
    low = body.lower()
    if status in (401, 403):
        return "invalid"
    if status in (400, 402, 429) and any(h in low for h in BILLING_HINTS):
        return "billing"
    return None


def message(provider: str, kind: str, detail: str = "") -> str:
    name = NAMES.get(provider, provider)
    fix = f"run `jarvis keys set {provider}`"
    return {
        "missing": f"Jarvis: there's no {name} key yet; {fix}.",
        "invalid": f"Jarvis: the {name} key was rejected (invalid, revoked or expired); {fix}.",
        "billing": f"Jarvis: {name} refused the call for billing reasons (out of credit or over quota). "
                   f"Top up at {BILLING_PAGES.get(provider, '')}.",
        "expired": f"Jarvis: the {name} key's expiry date has passed; {fix}.",
        "expiring": f"Jarvis: the {name} key expires in {detail} days; {fix} with a new one.",
        "unreachable": f"Jarvis: couldn't reach {name} to check the key ({detail}).",
    }.get(kind, f"Jarvis: {name} call failed ({detail}).")


# -- checks -----------------------------------------------------------------------------
def check(provider: str, timeout: float = 15) -> dict:
    """Validate one key with a free call, record the result, alert if it's a key problem."""
    now = datetime.now().isoformat(timespec="seconds")
    try:
        key = keystore.get(provider)
    except keystore.KeyMissing:
        return _update(provider, health={"ok": False, "kind": "missing", "checked": now,
                                         "message": message(provider, "missing")})["health"]
    url, headers = CHECKS[provider]
    req = urllib.request.Request(url, headers=headers(key))
    kind, detail = None, ""
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            pass
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:500]
        kind = classify(e.code, body) or "error"
        detail = f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        kind, detail = "unreachable", str(getattr(e, "reason", e))[:120]
    if kind is None:
        left = days_left(provider)
        if left is not None and left < 0:
            kind = "expired"
        elif left is not None and left <= WARN_DAYS:
            kind, detail = "expiring", str(left)
    health = {"ok": kind in (None, "expiring"), "kind": kind, "checked": now,
              "message": message(provider, kind, detail) if kind else "Key works."}
    return _update(provider, health=health)["health"]


def configured() -> list[str]:
    """Providers worth checking: ones with a key, or ones Jarvis knows about."""
    data = load()
    return [p for p in config.PROVIDERS if p in data or keystore.has(p)]


def check_all(alert_on_problems: bool = True) -> dict[str, dict]:
    results = {}
    for p in configured():
        h = check(p)
        results[p] = h
        if alert_on_problems and h.get("kind") and h["kind"] != "unreachable":
            alert(p, h["kind"], h["message"])
    return results


def summary() -> dict[str, dict]:
    """For the dashboard: per provider, whether a key exists, expiry and last health."""
    data = load()
    out = {}
    for p in config.PROVIDERS:
        meta = data.get(p, {})
        has = keystore.has(p)
        health = meta.get("health") or {}
        left = days_left(p) if has else None
        state = ("missing" if p in data else "unused") if not has else ("bad" if health.get("ok") is False else
                                           "warn" if (left is not None and left <= WARN_DAYS) else
                                           "ok" if health.get("ok") else "unchecked")
        out[p] = {"has_key": has, "expires": meta.get("expires"), "days_left": left, "state": state,
                  "health": health, "key_page": KEY_PAGES[p]}
    return out


# -- gateway hooks ------------------------------------------------------------------------
def on_success(provider: str) -> None:
    h = load().get(provider, {}).get("health") or {}
    if h.get("ok") is False and h.get("kind") in ("invalid", "billing", "missing"):
        _update(provider, health={"ok": True, "kind": None, "checked": datetime.now().isoformat(timespec="seconds"),
                                  "message": "Key works."})


def on_failure(provider: str, kind: str, detail: str = "") -> str:
    msg = message(provider, kind, detail)
    _update(provider, health={"ok": False, "kind": kind, "checked": datetime.now().isoformat(timespec="seconds"),
                              "message": msg})
    alert(provider, kind, msg)
    return msg


# -- alerts and the fix flow -------------------------------------------------------------
def _ui_allowed() -> bool:
    return sys.platform == "darwin" and not os.environ.get("JARVIS_NO_UI")


def _osascript(script: str, timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=timeout)


def _q(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def alert(provider: str, kind: str, msg: str) -> bool:
    """Notify once per 12h per problem. Returns True if an alert went out."""
    key = f"{provider}:{kind}"
    with _lock:
        data = load()
        alerts = data.setdefault("_alerts", {})
        if time.time() - alerts.get(key, 0) < ALERT_EVERY:
            return False
        alerts[key] = time.time()
        _save(data)
    _note(provider, kind, msg)
    if _ui_allowed():
        try:
            _osascript(f"display notification {_q(msg)} with title \"Jarvis\" sound name \"Basso\"", timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if kind in KEY_KINDS | {"billing"}:
            threading.Thread(target=offer_help, args=(provider, kind, msg), daemon=True).start()
    return True


def _note(provider: str, kind: str, msg: str) -> None:
    try:
        from . import obsidian
        line = f"- {datetime.now():%Y-%m-%d %H:%M} · **{NAMES.get(provider, provider)}** · {kind}: {msg}\n"
        obsidian.write("Claude/Jarvis/Key alerts.md", line, mode="append")
    except Exception:  # the vault being unavailable must never break a gateway call
        pass


def offer_help(provider: str, kind: str, msg: str) -> bool:
    """Ask in a dialog; on "Help me fix it", open the page and a ready Terminal."""
    if provider in _dialog_open:
        return False
    _dialog_open.add(provider)
    try:
        script = (f"display dialog {_q(msg + chr(10) + chr(10) + 'Want help updating it?')} "
                  f"with title \"Jarvis\" buttons {{\"Not now\", \"Help me fix it\"}} "
                  f"default button \"Help me fix it\" with icon caution giving up after 3600")
        try:
            r = _osascript(script, timeout=3700)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if "Help me fix it" in r.stdout:
            open_fix(provider, kind)
            return True
        return False
    finally:
        _dialog_open.discard(provider)


def _jarvis_bin() -> str:
    return shutil.which("jarvis") or str(Path("~/.local/bin/jarvis").expanduser())


def fix_script(provider: str, kind: str) -> Path:
    """A .command file Terminal runs: prompts for the new key, saves it, checks it."""
    j = shlex.quote(_jarvis_bin())
    name = NAMES.get(provider, provider)
    page = BILLING_PAGES[provider] if kind == "billing" else KEY_PAGES[provider]
    body = f"""#!/bin/zsh
clear
echo "Jarvis: update the {name} key"
echo
echo "1. In the browser tab that just opened ({page}),"
echo "   create a new key and copy it."
echo "2. Paste it below (it stays hidden) and press Return."
echo
{j} keys set {provider} || exit 1
echo
{j} keys check {provider}
echo
echo "Done. You can close this window."
"""
    if kind == "billing":
        body = f"""#!/bin/zsh
clear
echo "Jarvis: {name} refused calls for billing reasons."
echo "Add credit or raise the limit in the browser tab that just opened, then press Return to re-check."
read -r _
{j} keys check {provider}
echo
echo "If a new key is needed instead, run: jarvis keys set {provider}"
"""
    p = config.ensure_home() / f"fix-{provider}.command"
    p.write_text(body)
    os.chmod(p, 0o700)
    return p


def open_fix(provider: str, kind: str = "invalid") -> dict:
    page = BILLING_PAGES[provider] if kind == "billing" else KEY_PAGES[provider]
    script = fix_script(provider, kind)
    if not _ui_allowed():
        return {"ok": True, "page": page, "script": str(script), "opened": False}
    subprocess.run(["/usr/bin/open", page])
    subprocess.run(["/usr/bin/open", "-a", "Terminal", str(script)])
    return {"ok": True, "page": page, "script": str(script), "opened": True}


def mark_checked() -> None:
    with _lock:
        data = load()
        data["_last_check"] = time.time()
        _save(data)
