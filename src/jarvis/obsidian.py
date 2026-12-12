"""Obsidian vault access. Reads anywhere in the vaults; writes only to allow-listed folders.

The write allow-list ([obsidian] write_folders, default ["Claude"]) is enforced here in
code, against the fully resolved path, so `..` and symlinks can't escape it. Writes are
atomic (temp file + rename in the same folder) to keep iCloud from syncing half a file.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import config


class VaultError(ValueError):
    pass


SKIP_DIRS = {"node_modules", "venv", ".venv", "__pycache__", "dist", "build"}
SF_DATALESS = 0x40000000  # iCloud evicted the contents; reading would block on a download


def _dataless(p: Path) -> bool:
    try:
        return bool(p.stat().st_flags & SF_DATALESS)
    except (OSError, AttributeError):
        return False


@dataclass
class Hit:
    path: str
    score: int
    snippet: str


def vault() -> Path:
    return Path(config.load()["obsidian"]["vault"]).expanduser().resolve()


def _resolve(rel: str, root: Path | None = None) -> Path:
    root = root or vault()
    rel = rel.strip().lstrip("/")
    if not rel:
        raise VaultError("empty path")
    p = (root / rel).resolve()
    if p != root and root not in p.parents:
        raise VaultError(f"{rel} is outside the vault")
    if ".obsidian" in p.relative_to(root).parts:
        raise VaultError("Jarvis doesn't touch .obsidian")
    return p


def writable(rel: str) -> bool:
    root = vault()
    try:
        p = _resolve(rel, root)
    except VaultError:
        return False
    for folder in config.load()["obsidian"]["write_folders"]:
        allowed = (root / folder).resolve()
        if p == allowed or allowed in p.parents:
            return True
    return False


def read(rel: str) -> str:
    p = _resolve(rel)
    if not p.is_file():
        raise VaultError(f"No note at {rel}")
    return p.read_text(encoding="utf-8", errors="replace")


def listdir(rel: str = "") -> list[str]:
    root = vault()
    p = _resolve(rel, root) if rel.strip("/ ") else root
    if not p.is_dir():
        raise VaultError(f"No folder at {rel}")
    out = []
    for c in sorted(p.iterdir()):
        if c.name.startswith("."):
            continue
        out.append(str(c.relative_to(root)) + ("/" if c.is_dir() else ""))
    return out


def search(query: str, limit: int = 20, folder: str = "") -> list[Hit]:
    root = vault()
    base = _resolve(folder, root) if folder.strip("/ ") else root
    terms = [t.lower() for t in re.findall(r"\w+", query) if len(t) > 1]
    if not terms:
        return []
    hits: list[Hit] = []
    for dirpath, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        for f in files:
            if not f.endswith(".md"):
                continue
            p = Path(dirpath) / f
            if _dataless(p):
                continue  # not downloaded on this Mac; skip rather than stall the search
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            low = text.lower()
            name = f.lower()
            if not all(t in low or t in name for t in terms):
                continue
            score = sum(low.count(t) + 5 * name.count(t) for t in terms)
            i = low.find(terms[0])
            snippet = text[max(0, i - 80): i + 160].replace("\n", " ").strip() if i >= 0 else text[:200]
            hits.append(Hit(str(p.relative_to(root)), score, snippet))
    hits.sort(key=lambda h: -h.score)
    return hits[:limit]


def write(rel: str, content: str, mode: str = "overwrite") -> Path:
    """mode: "create" (fail if it exists), "overwrite", or "append"."""
    if not rel.endswith(".md"):
        rel += ".md"
    if not writable(rel):
        folders = ", ".join(config.load()["obsidian"]["write_folders"])
        raise VaultError(f"Jarvis may only write inside: {folders}. Refused: {rel}")
    p = _resolve(rel)
    if mode == "create" and p.exists():
        raise VaultError(f"{rel} already exists")
    if mode == "append" and p.exists():
        existing = p.read_text(encoding="utf-8")
        content = existing + ("" if existing.endswith("\n") else "\n") + content
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".jarvis-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, p)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return p
