"""Per-pantheon gateway tokens. Only SHA-256 hashes are stored on disk."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import datetime, timezone

from . import config


def _path():
    return config.home() / "tokens.json"


def _read() -> dict:
    p = _path()
    return json.loads(p.read_text()) if p.exists() else {}


def _write(data: dict) -> None:
    config.ensure_home()
    p = _path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue(name: str) -> str:
    """Create a new token for `name`, replacing any earlier one. Returns it once."""
    token = f"jv-{name}-{secrets.token_urlsafe(24)}"
    data = {h: v for h, v in _read().items() if v["name"] != name}
    data[_hash(token)] = {"name": name, "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _write(data)
    return token


def revoke(name: str) -> bool:
    data = _read()
    kept = {h: v for h, v in data.items() if v["name"] != name}
    _write(kept)
    return len(kept) != len(data)


def lookup(token: str | None) -> str | None:
    if not token:
        return None
    entry = _read().get(_hash(token.strip()))
    return entry["name"] if entry else None


def names() -> list[dict]:
    return sorted(_read().values(), key=lambda v: v["name"])


def issue_cli() -> str:
    """The token `jarvis ask` uses, kept in ~/.jarvis/cli-token (mode 600)."""
    p = config.home() / "cli-token"
    if p.exists():
        tok = p.read_text().strip()
        if lookup(tok) == "jarvis-cli":
            return tok
    tok = issue("jarvis-cli")
    p.write_text(tok)
    os.chmod(p, 0o600)
    return tok
