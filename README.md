# Jarvis

Ayser's local assistant. One daemon on `127.0.0.1:8777`, kept running by launchd, that:

- **holds every LLM provider key** (macOS Keychain) and serves an **LLM gateway** for the pantheons, with per-pantheon tokens, usage logging, daily limits and central model switching
- shows a **dashboard** of pantheons and stone apps, with launch buttons
- **launches** pantheons and Mac apps
- reads the **Obsidian** vault and writes only inside `Claude/`
- runs a read-only **MCP server** so Claude and Cursor can ask about Heimdall, Midas and the vault, with sensitive numbers masked

The design comes from [docs/feasibility-study.md](docs/feasibility-study.md).

## Install

```bash
cd ~/playground/jarvis
uv tool install -e '.[server]'      # puts `jarvis` on PATH (~/.local/bin)
jarvis service install              # start at login, restart on crash
jarvis keys set anthropic           # paste the key at the hidden prompt; repeat for openai / gemini
jarvis dashboard
```

`jarvis service status | restart | uninstall` manage the launchd agent (`local.jarvis.daemon`).
Daemon logs are in `~/.jarvis/logs/daemon.log`.

## LLM gateway

Pantheons never see a provider key. Each gets a Jarvis token:

```bash
jarvis token issue heimdall
```

That prints the settings to use. Two API shapes are served:

| Endpoint | Shape | Routes to |
|---|---|---|
| `/anthropic/v1/messages` | Anthropic Messages (streaming too) | Anthropic |
| `/openai/v1/chat/completions` | OpenAI Chat Completions (streaming too) | OpenAI, or Anthropic / Gemini's OpenAI-compatible endpoints, chosen by model name |

The token goes in `x-api-key` or `Authorization: Bearer`.

**Model switching.** Ask for an alias (`fast`, `smart`, `best`) and Jarvis picks the real model. Change the mapping, or force one pantheon onto a model, in `~/.jarvis/config.toml`:

```toml
[aliases]
fast = "claude-haiku-5-5"
smart = "claude-sonnet-5-5"

[pantheons.heimdall]
model = "fast"            # every Heimdall call uses this, whatever it asks for
daily_requests = 200      # 0 = no limit
daily_tokens = 500000
```

Usage: `jarvis usage`, or the dashboard.

### Key health

```bash
jarvis keys set anthropic --expires 2027-06-01   # expiry is optional
jarvis keys list                                 # expiry dates and last check
jarvis keys check                                # test now (lists models: no tokens spent)
jarvis keys fix anthropic                        # open the key page + a Terminal ready to paste
```

- The daemon checks every key once a day. A key within 14 days of its expiry date shows amber; a rejected, missing or expired key shows red, with a **Fix** button on the dashboard.
- When a provider rejects a key (401/403) or refuses a call for billing reasons, the pantheon gets a plain error such as *"Jarvis: the Anthropic key was rejected (invalid, revoked or expired); run `jarvis keys set anthropic`."*
- On any key problem Jarvis posts a macOS notification, appends a line to `Claude/Jarvis/Key alerts.md` in the vault, and asks in a dialog **"Want help updating it?"**. Choosing *Help me fix it* opens the provider's key page (or billing page) in your browser and a Terminal window already at the hidden `jarvis keys set <provider>` prompt; once you paste the key it re-checks it. Each problem alerts at most once every 12 hours, and saving a new key resets that.

### Shared client library

Any Python pantheon can `pip install -e ~/playground/jarvis` (no dependencies) and:

```python
from jarvis.client import Jarvis
text = Jarvis("midas").complete("Summarise ...", model="smart")
```

It uses `JARVIS_TOKEN` and calls the gateway. If the gateway is down, it reads the provider key from the Keychain itself, applies the same aliases, and still logs usage.

### Pointing pantheons at Jarvis

- **Heimdall**: no code change. In `heimdall/worker/.env` set `LLM_BASE_URL=http://127.0.0.1:8777/openai/v1`, `LLM_API_KEY=<token>`, `LLM_MODEL=fast`.
- **Midas**: `midas/ask.py` hard-codes `https://api.anthropic.com/v1/messages`; it needs to read the base URL from an env var (one line), then use `http://127.0.0.1:8777/anthropic/v1/messages` with the token as its key.

## Registry

Jarvis knows pantheons and stone apps from manifests. Bundled ones live in `src/jarvis/manifests/`; a `jarvis.toml` at the root of any folder in `~/playground` adds a new one or overrides a bundled one.

```toml
name = "heimdall"
kind = "pantheon"            # or "stone"
cwd = "worker"               # commands run here
port = 8765
launch = ".venv/bin/python -m heimdall dashboard --port {port} --no-open"
status = ".venv/bin/python -m heimdall status --json"   # the status contract, below
status_text = ".venv/bin/python -m heimdall show"       # fallback: plain text
[mcp.overview]
command = ".venv/bin/python -m heimdall show"
description = "..."
# stone apps: bundle_id = "aysersHobbies.mica", activity_dir = "~/Library/Mobile Documents/..."
```

**Status contract.** A pantheon's `status` command (or a file at `~/.jarvis/status/<name>.json`) returns:

```json
{"last_run": "2026-12-12T08:00:00", "ok": true, "summary": "One line", "needs_attention": ["..."]}
```

Khnum's UI runs on 8766 under Jarvis, since Heimdall's dashboard also defaults to 8765.

## Stone-app activity (JarvisKit)

`JarvisKit/` is a one-file Swift logger the stone apps vendor (Quartz, Slate, Mica, Jade, Graphite). Each app writes small JSON lines to the shared iCloud container `iCloud.aysersHobbies.jarvis`, one file per device per month, so actions on the iPhone, iPad and Mac all reach Jarvis with no Swift on the Mac side:

```swift
JarvisActivity.configure(app: "quartz")                  // at launch; also records each time the app comes forward
JarvisActivity.log("event.created", detail: "Lisbon")    // short titles only, never amounts or bodies
JarvisActivity.synced()
JarvisActivity.setCounts(["upcoming": 3])
```

Each app needs `iCloud.aysersHobbies.jarvis` in its iCloud container and ubiquity container entitlements (CloudDocuments). Jarvis reads `~/Library/Mobile Documents/iCloud~aysersHobbies~jarvis/Documents`:

```bash
jarvis activity            # everything, newest first
jarvis activity slate --days 30
```

The dashboard's stone cards show last opened and synced, devices, counts and recent actions; the MCP server has a `stone_activity` tool. To update an app's copy, re-copy `JarvisKit/Sources/JarvisKit/JarvisActivity.swift` (`swift test` in `JarvisKit/` builds it in Swift 6 with MainActor default isolation, the strictest setting the apps use).

## MCP server (Claude, Cursor)

Read-only. Tools: `jarvis_status`, `pantheon_status`, `llm_usage`, `stone_activity`, `obsidian_search`, `obsidian_read`, `obsidian_list`, plus one per `[mcp.*]` manifest entry (`heimdall_overview`, `midas_overview`). Receipt, A-, account and card numbers, SSNs and emails are always masked; money amounts are masked unless `[mcp] show_amounts = true`.

```bash
claude mcp add jarvis --scope user -- ~/.local/bin/jarvis mcp
```

Cursor / Claude desktop (`mcpServers` in their JSON config):

```json
{"jarvis": {"command": "/Users/ayserchoudhury/.local/bin/jarvis", "args": ["mcp"]}}
```

## Obsidian

```bash
jarvis notes search "immigration"
jarvis notes read "command-center/command-center/Initiatives/Immigration.md"
echo "..." | jarvis notes write "Claude/Jarvis/log.md" --append
```

Writes outside `[obsidian] write_folders` (default `["Claude"]`) are refused in code. Search skips notes iCloud hasn't downloaded to this Mac.

## Development

```bash
uv venv && uv pip install -e '.[server,dev]'
.venv/bin/pytest
```

Tests use a throwaway `JARVIS_HOME` and fake keys; they never touch the Keychain or a provider.
