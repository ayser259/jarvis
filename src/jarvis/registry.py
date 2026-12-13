"""Registry of pantheons and stone apps.

Two sources, later wins:
  1. Manifests bundled with Jarvis (src/jarvis/manifests/*.toml), so nothing in the
     other repos has to change for Jarvis to know about them.
  2. A `jarvis.toml` at the root of any folder under the registry roots
     (~/playground by default). New projects show up just by adding one.
"""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import config

BUNDLED = Path(__file__).parent / "manifests"


@dataclass
class Entry:
    name: str
    kind: str  # "pantheon" | "stone"
    description: str = ""
    path: Path | None = None
    cwd: str | None = None           # subfolder of path that commands run in
    port: int | None = None
    launch: str | None = None
    status: str | None = None        # command printing the status JSON contract
    status_text: str | None = None   # fallback command printing plain text
    llm: bool = False
    obsidian_note: str | None = None
    bundle_id: str | None = None
    mac_app: bool = True             # False for iPhone/iPad-only stone apps
    activity_dir: Path | None = None
    mcp: dict = field(default_factory=dict)
    source: str = "bundled"

    @property
    def workdir(self) -> Path | None:
        if not self.path:
            return None
        return self.path / self.cwd if self.cwd else self.path

    @property
    def url(self) -> str | None:
        return f"http://127.0.0.1:{self.port}" if self.port else None

    def command(self, template: str) -> str:
        return template.replace("{port}", str(self.port or ""))


def _expand(p: str | None) -> Path | None:
    return Path(p).expanduser() if p else None


def _entry(data: dict, source: str, repo: Path | None = None) -> Entry:
    known = Entry.__dataclass_fields__
    kwargs = {k: v for k, v in data.items() if k in known}
    kwargs["path"] = repo or _expand(data.get("path"))
    kwargs["activity_dir"] = _expand(data.get("activity_dir"))
    kwargs["source"] = source
    return Entry(**kwargs)


def load() -> dict[str, Entry]:
    entries: dict[str, Entry] = {}
    for f in sorted(BUNDLED.glob("*.toml")):
        data = tomllib.loads(f.read_text())
        entries[data["name"]] = _entry(data, "bundled")
    for root in config.load()["registry"]["roots"]:
        for f in sorted(Path(root).expanduser().glob("*/jarvis.toml")):
            try:
                data = tomllib.loads(f.read_text())
            except tomllib.TOMLDecodeError:
                continue
            data.setdefault("name", f.parent.name.lower())
            base = entries.get(data["name"])
            merged = {**(base.__dict__ if base else {}), **data}
            merged.pop("source", None)
            entries[data["name"]] = _entry(merged, str(f), repo=f.parent)
    return entries


def get(name: str) -> Entry:
    entries = load()
    if name not in entries:
        raise KeyError(f"Unknown pantheon or app: {name}. Known: {', '.join(sorted(entries))}")
    return entries[name]
