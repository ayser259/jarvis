"""Jarvis MCP server (stdio) for Claude and Cursor. Read-only.

Every tool only reads. Whatever a tool returns is sent to the model provider, so all
output goes through jarvis.mask first: receipt, A-, account and card numbers are always
masked, and money amounts are masked unless [mcp] show_amounts = true.

Pantheon tools come from manifests: an `[mcp.<tool>]` table with a `command` becomes a
`<pantheon>_<tool>` tool, so a new pantheon's tools show up without changing Jarvis.
"""
from __future__ import annotations

import json

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import activity, config, obsidian, registry, runner, status, usage
from .mask import mask

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def _safe(text: str) -> str:
    return mask(text, show_amounts=bool(config.load()["mcp"].get("show_amounts")))


def _brief(s: dict) -> dict:
    keep = ("name", "kind", "description", "running", "installed", "ok", "last_run", "last_activity",
            "last_opened", "last_synced", "counts", "needs_attention", "note")
    out = {k: s[k] for k in keep if k in s}
    if s.get("summary"):
        out["summary"] = s["summary"][:1500]
    return out


def build() -> MCPServer:
    server = MCPServer(
        name="jarvis",
        instructions=(
            "Jarvis is Ayser's local assistant. These tools read the status of Ayser's pantheons "
            "(local agents such as Heimdall, the green card tracker, and Midas, the investment book), "
            "stone apps, LLM usage and the Obsidian vault. All tools are read-only. Sensitive numbers "
            "are masked on purpose; don't ask for them unmasked."
        ),
    )

    def jarvis_status() -> str:
        """Status of every pantheon and stone app: running, last run, summary, what needs attention."""
        return _safe(json.dumps([_brief(s) for s in status.all_()], indent=1))

    def pantheon_status(name: str) -> str:
        """Detailed status of one pantheon or stone app, by name (e.g. "heimdall", "midas", "mica")."""
        return _safe(json.dumps(status.one(registry.get(name.lower())), indent=1))

    def llm_usage(days: int = 7) -> str:
        """LLM calls made through Jarvis in the last `days` days, per pantheon and model."""
        return json.dumps(usage.summary(max(1, min(days, 90))), indent=1)

    def stone_activity(app: str = "", days: int = 7, limit: int = 50) -> str:
        """Recent actions in Ayser's stone apps (Quartz, Slate, Mica, Jade, Graphite) across iPhone, iPad
        and Mac, newest first. Leave `app` empty for all apps."""
        evs = activity.events(app.lower() or None, max(1, min(days, 60)), max(1, min(limit, 200)))
        keep = ("local_time", "app", "platform", "event", "detail", "counts")
        return _safe(json.dumps([{k: e[k] for k in keep if e.get(k) is not None} for e in evs], indent=1))

    def obsidian_search(query: str, limit: int = 10, folder: str = "") -> str:
        """Search Ayser's Obsidian vault (Markdown notes). Optional folder narrows it, e.g. "command-center"."""
        hits = obsidian.search(query, max(1, min(limit, 50)), folder)
        return _safe(json.dumps([h.__dict__ for h in hits], indent=1))

    def obsidian_read(path: str) -> str:
        """Read one note by its path inside the vault, as returned by obsidian_search."""
        return _safe(obsidian.read(path)[:20000])

    def obsidian_list(folder: str = "") -> str:
        """List notes and folders in a vault folder ("" for the top level)."""
        return "\n".join(obsidian.listdir(folder))

    for fn in (jarvis_status, pantheon_status, llm_usage, stone_activity, obsidian_search, obsidian_read, obsidian_list):
        server.add_tool(fn, annotations=READ_ONLY)

    for entry in registry.load().values():
        for tool, spec in (entry.mcp or {}).items():
            if not isinstance(spec, dict) or not spec.get("command"):
                continue

            def make(e=entry, cmd=spec["command"]):
                def tool_fn() -> str:
                    code, text = runner.run(e, cmd, timeout=60)
                    prefix = "" if code == 0 else f"(exit {code})\n"
                    return _safe(prefix + text[:12000])
                return tool_fn

            server.add_tool(make(), name=f"{entry.name}_{tool}",
                            description=spec.get("description", f"{tool} from {entry.name}") +
                            " Read-only; sensitive numbers masked.",
                            annotations=READ_ONLY)
    return server


def main() -> None:
    build().run("stdio")
