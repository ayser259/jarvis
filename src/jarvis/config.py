"""Jarvis settings. Standard library only: the client library imports this too.

Everything lives under ~/.jarvis (override with JARVIS_HOME):

    config.toml   your settings, merged over DEFAULTS below
    tokens.json   per-pantheon gateway tokens (hashes only)
    jarvis.db     LLM usage log
    status/       optional <name>.json status files written by pantheons
    logs/         daemon logs
"""
from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path

DEFAULTS: dict = {
    "server": {"host": "127.0.0.1", "port": 8777},
    # Central model switching. Pantheons ask for an alias ("fast") and Jarvis decides
    # which real model that means today.
    "aliases": {
        "fast": "claude-haiku-5-5",
        "smart": "claude-sonnet-5-5",
        "best": "claude-opus-5-5",
    },
    # Per-pantheon settings: model (forces every call to this model or alias),
    # daily_requests and daily_tokens (0 = no limit).
    "pantheons": {},
    "limits": {"daily_requests": 500, "daily_tokens": 2_000_000},
    "registry": {"roots": ["~/playground"]},
    "obsidian": {
        "vault": "~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Obsidian iCloud",
        "write_folders": ["Claude"],
        "read_only_vaults": ["~/playground"],
    },
    "mcp": {"show_amounts": False},
}

PROVIDERS = ("anthropic", "openai", "gemini")


def home() -> Path:
    return Path(os.environ.get("JARVIS_HOME", "~/.jarvis")).expanduser()


def config_path() -> Path:
    return home() / "config.toml"


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    path = config_path()
    if path.exists():
        with path.open("rb") as f:
            return _merge(DEFAULTS, tomllib.load(f))
    return copy.deepcopy(DEFAULTS)


def ensure_home() -> Path:
    h = home()
    for sub in ("", "status", "logs"):
        (h / sub).mkdir(parents=True, exist_ok=True)
    os.chmod(h, 0o700)
    return h


def gateway_url(cfg: dict | None = None) -> str:
    if os.environ.get("JARVIS_URL"):
        return os.environ["JARVIS_URL"].rstrip("/")
    s = (cfg or load())["server"]
    return f"http://{s['host']}:{s['port']}"


def pantheon_settings(cfg: dict, name: str | None) -> dict:
    limits = dict(cfg["limits"])
    limits.update(cfg.get("pantheons", {}).get(name or "", {}))
    return limits


def resolve_model(cfg: dict, pantheon: str | None, requested: str | None) -> str:
    """Apply the pantheon's forced model (if any), then expand aliases."""
    forced = cfg.get("pantheons", {}).get(pantheon or "", {}).get("model")
    model = forced or requested or "fast"
    return cfg["aliases"].get(model, model)


def provider_for(model: str) -> str:
    m = model.lower()
    if m.startswith("claude"):
        return "anthropic"
    if m.startswith("gemini"):
        return "gemini"
    return "openai"
