# Jarvis feasibility study

Dec 12, 2026 · written for Ayser · read-only survey, nothing in other repos was changed

## Bottom line

Everything you described is possible on your Mac with your current setup. Nothing needs a hack or a workaround that Apple or the providers forbid. Three of the five capabilities can be built on what exists today. Two need small, one-time changes inside each app or pantheon, because some data lives in places only a signed Apple app can read.

| # | Capability | Verdict | Main caveat |
|---|---|---|---|
| 1 | Jarvis holds every API key; pantheons inherit LLM access | **Feasible** | iPhone apps can't reach a gateway on your Mac, so they need a separate answer (shared iCloud Keychain) |
| 2 | Dashboard: pantheon last-updated + actions from stone apps | **Pantheons: feasible. Stone apps: feasible with caveats** | Slate (CloudKit), Quartz (iCloud key-value) and Jade (no sync at all) can't be read by a plain script; they need a small shared "activity" package or a signed Jarvis Mac helper |
| 3 | Launch pantheons and apps on the Mac | **Feasible** | Stone apps exist only as Xcode Debug builds today; install them to /Applications first. Heimdall and Khnum both use port 8765 |
| 4 | Read and update Obsidian | **Feasible** | Plain Markdown files. Writes should be limited to the `Claude` folder, and iCloud sync can produce conflict copies |
| 5 | Midas / Heimdall data inside Claude and Cursor | **Feasible** | Do it as an MCP server. Financial and immigration data leaves your Mac for the model provider whenever a tool returns it, so expose summaries and keep it read-only |

Recommended shape: **one local Jarvis daemon** (Python, like your pantheons) that runs at login and serves an LLM gateway, a dashboard, a launcher, an Obsidian module and an MCP server, all on `127.0.0.1`. Later, add **a small signed Swift menu-bar helper** for the Apple-only data (CloudKit, iCloud key-value, Keychain). Details and a phased plan are below.

---

## 1. What's in the playground

The playground has 18 folders. It is also itself an Obsidian vault (there's a `.obsidian` folder at its root, and Obsidian lists it as a vault).

### Pantheons (local agents)

| Repo | What it is | Stack | Data | LLM today | "Last updated" signal | How it starts |
|---|---|---|---|---|---|---|
| **heimdall** | Green card tracker | Python worker + CLI, Supabase (Postgres), Resend email, GitHub Actions daily cron | Supabase cloud DB | Optional `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL`, OpenAI-compatible, writes the dashboard's "This update" paragraph. Only used when you run it on the Mac, not in the GitHub job | `job_runs` table (job, started_at, finished_at, ok, error, stats) — ideal | `heimdall` zsh function → `worker/.venv/bin/python -m heimdall`; `heimdall dashboard` serves on **127.0.0.1:8765** |
| **midas** | Investment book | Python, Flask, local Postgres (`postgresql://localhost:5432/midas`), yfinance | Local Postgres; keys in `midas/.env` (gitignored) | `ANTHROPIC_API_KEY` read from `.env`, **URL hard-coded** to `api.anthropic.com` in `midas/ask.py` | `instruments.last_synced_at`, price dates | `midas` zsh function → `.venv/bin/midas`; web on **127.0.0.1:8741** |
| **Khnum** | File/icon converter | Python CLI (uv tool), local web UI | None (stateless) | None, deliberately offline | None; it's a tool, not a tracker | `khnum` on PATH; `khnum ui` on **127.0.0.1:8765** (clashes with Heimdall) |

### Stone apps

| Repo | What it is | Mac app? | Storage / sync | LLM today | Readable from outside the app? |
|---|---|---|---|---|---|
| **quartz** | Countdown widgets | Yes (multiplatform target; Debug build in DerivedData) | App Group `group.aysersHobbies.quartz` (events.json) + iCloud key-value store | Apple on-device Foundation Models only | Partly. KVS only by an app with the same KVS entitlement; the Mac App Group file only on the Mac |
| **slate** | Voice recorder + summaries | Yes (`slate-macOS`, Debug build) | SwiftData synced with CloudKit `iCloud.aysersHobbies.slate` | Own Keychain keys: Anthropic, OpenAI, Gemini | Only by a signed app with that CloudKit container entitlement |
| **mica** | Personal finance / splits | Yes (`mica.app`, Debug build) | iCloud Documents `iCloud.aysersHobbies.mica` — **CSV + JSON files**, plus a Supabase "hub" | Own Keychain (`AIKeychain`), cloud + Apple models | **Yes, today.** Files are at `~/Library/Mobile Documents/iCloud~aysersHobbies~mica/Documents/` |
| **project-jade** | Inbox zero / Gmail | Yes (sandboxed Mac app + desktop variant, Debug builds) | Local JSON/caches only; CloudKit sync is explicitly a no-op | Own key stores, router for Claude/OpenAI/on-device | **Hard.** Data sits inside the app's sandbox and doesn't sync anywhere |
| **graphite** | Book reader with notes | Planned (iPad app on Apple silicon Mac); no Mac build found | SQLite (GRDB) + iCloud Documents export folder (`notes.md`, `index.md`, `summary.md`) | Own Keychain keys, three providers | **Yes** for the exported files once it's in use (`iCloud~app~graphite~reader`) |
| **flint** | Watch breathing app | Watch only | None | None | Nothing to read |
| hex-towers, CustomTimer, cozy-city-builder, mistborn, portfolio-site, emptymyinbox | Games, site, older experiments | — | — | — | Out of scope for Jarvis |

Two things matter across all of these:

- **Every Apple app is signed by the same team (`XFXK72ST27`, prefix `aysersHobbies`) and you have a paid developer account.** That's what makes the Apple-only parts possible: a Jarvis Mac app on the same team can be given access to the same iCloud containers, key-value stores and keychain groups.
- **LLM access has been rebuilt five times** (Heimdall, Midas, Slate, Mica, Jade, Graphite each have their own key handling). That confirms the pain you described.

---

## 2. Capability assessments

### 2.1 Central keys and LLM gateway — Feasible

**How it would work.** Jarvis runs a small HTTP gateway on `127.0.0.1` that speaks both the Anthropic Messages API and the OpenAI Chat Completions API. The real provider keys live in the macOS Keychain, owned by Jarvis. A pantheon calls Jarvis exactly as if it were the provider, with a Jarvis-issued token instead of a real key. Jarvis checks the token, attaches the real key, forwards the call and logs usage per pantheon.

- You can write this yourself (a few hundred lines; streaming passthrough is the only fiddly part) or run [LiteLLM](https://docs.litellm.ai/docs), an open-source gateway that already supports 100+ providers, per-client virtual keys and budgets. LiteLLM's virtual keys need a Postgres database, which you already run for Midas. I'd start with a thin custom proxy, since you only use three providers, and switch to LiteLLM if you want budgets and dashboards.
- **"Each new pantheon inherits everything automatically"** comes from a convention, not magic: a new pantheon reads `JARVIS_LLM_URL` and `JARVIS_TOKEN` (or a tiny shared `jarvis` Python client), and any model Jarvis has a key for is available to it. Adding a provider key to Jarvis makes it available to every pantheon at once.

**What each pantheon needs.**

- **Heimdall:** no code change. It already takes `LLM_BASE_URL`; point it at Jarvis.
- **Midas:** a one-line change, read the base URL from an env var instead of the hard-coded `api.anthropic.com` in `midas/ask.py`. Its Settings page currently writes keys to `.env`; that page would become "managed by Jarvis".

**Caveats.**

- **Don't set `ANTHROPIC_BASE_URL` globally in your shell.** Claude Code reads that same variable, so it would route through Jarvis too. Use Jarvis-specific variable names, or set them per pantheon.
- **Heimdall's daily GitHub Actions job can't reach your Mac.** Today that job doesn't use an LLM, so this is fine, but any cloud-run automation that needs a model will still need its own key (or Jarvis would have to be reachable from the internet, which I would not recommend).
- **iPhone/iPad apps can't use the Mac gateway** when you're away from home. For the stone apps, the clean option is a **shared iCloud Keychain access group** (for example `XFXK72ST27.aysersHobbies.shared`): Jarvis writes synchronizable keychain items once, and every stone app on the same team reads them on every device. This needs a keychain-access-groups entitlement in each app and a small change to each app's key lookup. Feasible, but it's per-app work, so it's a later phase.

### 2.2 Dashboard — pantheons Feasible; stone apps Feasible with caveats

**Pantheons.** Every pantheon should answer one question the same way: "when did you last run, did it work, what's new?" Today the data exists but in different shapes (Heimdall's `job_runs` in Supabase, Midas's `last_synced_at` in Postgres, nothing in Khnum). Recommended **status contract**:

- Each pantheon adds a `<name> status --json` command (or writes `~/.jarvis/status/<name>.json` after each run) with `last_run`, `ok`, `summary` and an optional `needs_attention` list.
- Jarvis reads those. No pantheon has to know about Jarvis's database, and Jarvis never needs Heimdall's Supabase service key.

This is about half a day per pantheon.

**Stone apps.** It depends on where each app keeps its data:

| App | How Jarvis reads it | Effort |
|---|---|---|
| Mica | Read the CSV/JSON in its iCloud Documents folder directly (file times give "last activity"; the CSV gives what changed) | Works today |
| Graphite | Read exported `notes.md` / `summary.md` in its iCloud folder | Works once Graphite is in use |
| Quartz | iCloud KVS or the App Group file. Needs a signed Jarvis Mac helper given Quartz's KVS identifier, or Quartz writes an activity event | Caveat |
| Slate | CloudKit private database. Only a signed app with the `iCloud.aysersHobbies.slate` entitlement can read it | Caveat |
| Jade | Local-only; nothing syncs. macOS also prompts before one app reads another app's sandbox container | Hard until Jade writes events somewhere |

Rather than teaching Jarvis five storage formats, the stronger long-term answer is **one shared activity feed**:

- A tiny Swift package (`JarvisKit`) that every stone app calls on meaningful actions: `Jarvis.log("recording.summarized", detail: …)`.
- It writes a small record to one shared CloudKit container (`iCloud.aysersHobbies.jarvis`), or to a shared iCloud Documents folder as JSON lines, which is easier to read from Python.
- The Jarvis helper reads that one place, whether the action happened on your iPhone, iPad or Mac.

This is a few lines per app plus one entitlement. Using iCloud Documents (JSON files) rather than CloudKit means the Python daemon can read it with no Swift at all. That's my recommendation for v1.

### 2.3 Launching apps and pantheons — Feasible

- **Mac apps:** `open -b <bundle id>` (or `open -a`), and URL schemes if you want to land on a specific screen. Quartz, Slate, Mica and Jade all have Mac targets.
- **Pantheons:** run their CLI and open their local web page. Note that `midas` and `heimdall` are **zsh functions, not programs on your PATH**, so Jarvis must call the venv binaries directly (`~/playground/midas/.venv/bin/midas`, `~/playground/heimdall/worker/.venv/bin/python -m heimdall`). Jarvis should also check whether one is already running (port check) and just focus it.

**Caveats.**

- The stone apps currently exist only as **Debug builds in Xcode's DerivedData** (several stale copies each). DerivedData is wiped and rebuilt freely, so Jarvis can't rely on it. Archive each Mac app into `/Applications` (or install via TestFlight for Mac), then launch by bundle ID.
- **Port clash:** Heimdall's dashboard and `khnum ui` both default to `127.0.0.1:8765`. A port registry in Jarvis's manifest fixes this.
- Graphite has no Mac build yet; Flint is watch-only.

### 2.4 Obsidian — Feasible

You have two vaults:

- `~/playground` (the playground folder itself)
- **`Obsidian iCloud`** at `~/Library/Mobile Documents/iCloud~md~obsidian/Documents/Obsidian iCloud`, about 6,000 notes, with your `command-center` system (Initiatives and People cards whose frontmatter has `status`, `current_state` and `last_updated`), plus `immigration`, `Claude` and others.

Vaults are plain Markdown files, so Jarvis can read and write them directly. For search, Obsidian 1.12 also ships an [official CLI](https://obsidian.md/help/cli), but it needs the Obsidian app running, so direct file access should be the default.

The command-center pattern lines up with the pantheons. For example, the `Immigration` initiative ↔ Heimdall: Jarvis could propose an updated `current_state` from Heimdall's latest status.

**Caveats.**

- **Write scope:** Jarvis should enforce a write allow-list in code, starting with only the `Claude` folder (your stated preference). Changes elsewhere would be proposals you accept.
- **iCloud conflicts:** if Obsidian on your phone edits the same note at the same time, iCloud makes a conflict copy. Jarvis should write whole files atomically and only write notes it owns.
- Your vault already has an `AGENTS.md` with rules for AI partners. Jarvis should follow it.

### 2.5 Pantheon data in Claude and Cursor — Feasible

The right tool here is **MCP** (Model Context Protocol). Claude Code, the Claude desktop app and Cursor can all connect to MCP servers. Jarvis would run one MCP server that fronts every pantheon. Each pantheon then appears as a set of tools:

- `heimdall_status`, `heimdall_cases`, `heimdall_deadlines`
- `midas_holdings`, `midas_brief`, `midas_ask`
- `obsidian_search`
- `jarvis_status` (everything in one call)

You configure it once in each client. Any new pantheon that follows the manifest convention shows up automatically.

**Design points.**

- **Thin adapters, not direct database access.** The MCP tools should call each pantheon's own CLI (`--json` output) or functions, not query Supabase or Postgres themselves. Then each pantheon stays the owner of its own logic, and the same `status --json` contract from 2.2 serves both the dashboard and the MCP server.
- **Read-only by default.** Actions that change things (refresh Heimdall, import into Midas) should be separate tools, clearly named, that you opt into.
- **Privacy:** whatever a tool returns is sent to Anthropic or Cursor's model provider. For Midas and Heimdall that's sensitive (holdings, case numbers, document expiry dates). Return summaries by default, mask account and receipt numbers (Midas's architecture doc already proposes stripping account numbers before AI calls), and keep raw exports out of the tools.
- **Transport:** stdio (the client starts Jarvis's MCP process) is simplest and works in all three clients. A local HTTP MCP endpoint on the running daemon also works and avoids starting a process per client.

---

## 3. Recommended architecture

```
                       ┌───────────────────────── Jarvis daemon (Python, launchd, 127.0.0.1) ─────────────────────────┐
 Heimdall ─┐           │  Registry      reads jarvis.toml manifests from ~/playground/*                                │
 Midas ────┼─ LLM ───▶ │  LLM gateway   /anthropic/v1/messages, /openai/v1/chat/completions → providers                │
 Khnum ────┘ calls     │  Status        runs `<pantheon> status --json`, reads Mica/Graphite/activity files            │
                       │  Launcher      open -b <bundle>, start pantheon CLIs, port registry                           │
 Browser ───────────▶  │  Dashboard     local web UI                                                                   │
 Claude / Cursor ───▶  │  MCP server    pantheon tools, Obsidian tools                                                 │
                       │  Obsidian      read both vaults; write only to allow-listed folders                           │
                       └──────────────────────────────────────────────────────────────────────────────────────────────┘
                                 ▲  macOS Keychain (provider keys)        ▲ iCloud Drive: Jarvis activity folder
                                 │                                        │
                 Later: JarvisBar (Swift menu-bar app, same team) ── CloudKit / KVS reads, shared iCloud Keychain for iOS
                 Stone apps (iPhone/iPad/Mac) ── JarvisKit.log(...) ──────┘
```

**Why Python for the core:** your pantheons are Python, the gateway and MCP server are simplest there, and it needs no Xcode signing. **Why a Swift helper later:** only a signed Apple app can read CloudKit and iCloud key-value data and share keychain items with iOS apps. Keep the helper small and let it hand data to the daemon.

**Per-repo manifest** (`jarvis.toml` in each repo), the single thing that makes new projects "just show up":

```toml
name = "heimdall"
kind = "pantheon"            # or "stone"
launch = "worker/.venv/bin/python -m heimdall dashboard"
port = 8765
status = "worker/.venv/bin/python -m heimdall status --json"
llm = true                   # gets JARVIS_LLM_URL + a token
obsidian_note = "command-center/Initiatives/Immigration.md"
mcp_tools = ["status", "cases", "deadlines"]
# stone apps instead: bundle_id = "aysersHobbies.mica"
```

---

## 4. Phased plan

| Phase | What | Changes outside Jarvis | Size |
|---|---|---|---|
| **0. Skeleton** | Daemon + launchd agent, manifest registry, Keychain key store, `jarvis` CLI | Add `jarvis.toml` to heimdall, midas, Khnum | Small |
| **1. Gateway** | Anthropic + OpenAI passthrough with per-pantheon tokens and usage log | Heimdall: env only. Midas: read base URL from env | Small–medium |
| **2. Dashboard + launcher** | Pantheon status cards, Mica/Graphite file reads, launch buttons, port registry | `status --json` in Heimdall and Midas; move Khnum or Heimdall off 8765; archive Mac apps to /Applications | Medium |
| **3. MCP server** | Pantheon tools + Obsidian search, read-only, masked output | None beyond phase 2's status/JSON commands (plus a couple more `--json` commands) | Small–medium |
| **4. Obsidian write-back** | Notes in `Claude/`, proposed updates to initiative cards | None | Small |
| **5. Stone app activity** | `JarvisKit` Swift package writing JSON events to a shared iCloud folder; dashboard feed | A few lines + one entitlement in each stone app; Jade gets its first sync point | Medium |
| **6. Apple-native helper** | JarvisBar menu-bar app: CloudKit (Slate), KVS (Quartz), shared iCloud Keychain so iOS apps drop their own key settings | Keychain group entitlement + key lookup change per app | Medium–large |

Phases 0–3 give you most of what you asked for (one place for keys, a dashboard of your pantheons, launching, and Midas/Heimdall inside Claude and Cursor) without touching any iOS code.

## 5. Decisions for you

1. **Gateway: own thin proxy or LiteLLM?** Recommendation: own thin proxy first.
2. **Stone app activity feed: iCloud JSON folder or CloudKit?** Recommendation: JSON folder, so Python can read it without the Swift helper.
3. **Obsidian write scope:** only `Claude/` for now, with other changes proposed rather than written? Recommendation: yes.
4. **Which vault is Jarvis's home:** `Obsidian iCloud` (your command center) or the playground vault? Recommendation: `Obsidian iCloud`, read-only on the playground vault.

## Sources

- [Obsidian CLI help](https://obsidian.md/help/cli)
- [LiteLLM docs](https://docs.litellm.ai/docs)
- [Claude Code LLM gateway docs](https://code.claude.com/docs/en/llm-gateway.md)
