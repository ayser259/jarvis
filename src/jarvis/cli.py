"""`jarvis` command line."""
from __future__ import annotations

import argparse
import getpass
import json
import subprocess
import sys

from . import config, keystore, tokens

HELP = """\
Jarvis: your local assistant.

  jarvis serve                      run the daemon in the foreground (launchd runs this for you)
  jarvis service install            start at login and restart on crash (launchd)
  jarvis service status|restart|uninstall

  jarvis keys set anthropic [--expires 2027-06-01]   store a key (hidden prompt), then check it
  jarvis keys list                  keys, expiry dates and last health check
  jarvis keys check [provider]      test keys now (free call; no tokens spent)
  jarvis keys expires anthropic 2027-06-01|none
  jarvis keys fix anthropic         open the key page and a Terminal ready to paste a new key
  jarvis keys delete openai

  jarvis token issue heimdall       a gateway token for one pantheon (shown once)
  jarvis token list | revoke <name>

  jarvis status [--json] [--fresh]  pantheons and stone apps
  jarvis launch midas               start a pantheon or open an app
  jarvis usage [--days 7]           LLM calls per pantheon
  jarvis activity [app] [--days 7]  what happened in the stone apps, on every device
  jarvis ask "question" [--model smart]   one-off LLM call through Jarvis

  jarvis notes search "query"       search the Obsidian vault
  jarvis notes read <path>
  jarvis notes write <path> [--append]    write stdin to a note (Claude/ only)

  jarvis mcp                        MCP server on stdio (for Claude / Cursor)
  jarvis dashboard                  open the dashboard
"""


def _keys(args) -> int:
    from . import keyhealth
    if args.action == "list":
        info = keyhealth.summary()
        for p, k in info.items():
            exp = f"expires {k['expires']} ({k['days_left']}d)" if k["expires"] else "no expiry set"
            h = k["health"]
            health = f"{'ok' if h.get('ok') else h.get('kind') or 'failing'} as of {h['checked']}" if h else "not checked"
            print(f"{p:10} {'set' if k['has_key'] else '-':4} {exp:28} {health}")
        return 0
    if args.action == "check":
        providers = [args.provider] if args.provider else keyhealth.configured()
        if not providers:
            print("No keys yet. Run: jarvis keys set anthropic")
            return 1
        bad = 0
        for p in providers:
            h = keyhealth.check(p)
            bad += not h.get("ok")
            print(f"{p:10} {'OK' if h.get('ok') else 'PROBLEM'}  {h.get('message')}")
        return 1 if bad else 0
    if not args.provider:
        print("Which provider? anthropic, openai or gemini", file=sys.stderr)
        return 2
    if args.action == "set":
        secret = sys.stdin.readline() if not sys.stdin.isatty() else getpass.getpass(f"{args.provider} key (hidden): ")
        keystore.set(args.provider, secret)
        keyhealth.key_saved(args.provider, args.expires)
        print(f"Saved the {args.provider} key in the Keychain." +
              (f" Jarvis will warn you from 14 days before {args.expires}." if args.expires else ""))
        h = keyhealth.check(args.provider)
        print(("Checked: it works." if h.get("ok") else f"But the check failed: {h.get('message')}"))
    elif args.action == "expires":
        when = None if args.date in (None, "none", "") else args.date
        keyhealth.set_expiry(args.provider, when)
        print(f"{args.provider}: " + (f"expires {when}" if when else "no expiry date"))
    elif args.action == "fix":
        kind = (keyhealth.load().get(args.provider, {}).get("health") or {}).get("kind") or "invalid"
        r = keyhealth.open_fix(args.provider, kind)
        print(f"Opened {r['page']} and a Terminal window to update the key.")
    elif args.action == "delete":
        print("Deleted." if keystore.delete(args.provider) else "There was no key.")
    return 0


def _token(args) -> int:
    if args.action == "issue":
        tok = tokens.issue(args.name)
        url = config.gateway_url()
        print(f"Token for {args.name} (shown once; replaces any earlier one):\n\n  {tok}\n")
        print("OpenAI-style clients (e.g. Heimdall's worker/.env):")
        print(f"  LLM_BASE_URL={url}/openai/v1\n  LLM_API_KEY={tok}\n  LLM_MODEL=fast")
        print("Anthropic-style clients:")
        print(f"  base URL {url}/anthropic   (the client adds /v1/messages)")
        print("Jarvis client library:")
        print(f"  JARVIS_TOKEN={tok}  JARVIS_PANTHEON={args.name}")
    elif args.action == "revoke":
        print("Revoked." if tokens.revoke(args.name) else "No token for that name.")
    else:
        for t in tokens.names():
            print(f"{t['name']:14} issued {t['created']}")
    return 0


def _status(args) -> int:
    from . import status
    data = status.all_(fresh=args.fresh)
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    for s in data:
        if s["kind"] == "pantheon":
            flag = "running" if s.get("running") else "stopped"
            print(f"● {s['name']:10} {flag:8} {s.get('last_run') or ''}")
            for line in (s.get("summary") or "").splitlines()[:6]:
                print(f"    {line}")
            for a in s.get("needs_attention") or []:
                print(f"    ! {a}")
        else:
            act = f"last activity {s['last_activity']}" if s.get("last_activity") else ""
            if s.get("counts"):
                act += "  " + ", ".join(f"{k} {v}" for k, v in s["counts"].items())
            inst = "installed" if s.get("installed") else "not installed"
            print(f"◆ {s['name']:10} {inst:13} {act}")
            if s.get("note"):
                print(f"    {s['note']}")
    return 0


def _notes(args) -> int:
    from . import obsidian
    if args.action == "search":
        for h in obsidian.search(args.target, args.limit):
            print(f"{h.path}\n    {h.snippet[:160]}")
    elif args.action == "read":
        print(obsidian.read(args.target))
    elif args.action == "ls":
        print("\n".join(obsidian.listdir(args.target or "")))
    elif args.action == "write":
        p = obsidian.write(args.target, sys.stdin.read(), "append" if args.append else "overwrite")
        print(f"Wrote {p}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jarvis", add_help=False)
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("serve")
    sub.add_parser("mcp")
    sub.add_parser("dashboard")
    sub.add_parser("help")
    s = sub.add_parser("service"); s.add_argument("action", choices=["install", "uninstall", "status", "restart"])
    k = sub.add_parser("keys"); k.add_argument("action", choices=["set", "list", "check", "expires", "fix", "delete"])
    k.add_argument("provider", nargs="?", choices=config.PROVIDERS); k.add_argument("date", nargs="?")
    k.add_argument("--expires", metavar="YYYY-MM-DD")
    t = sub.add_parser("token"); t.add_argument("action", choices=["issue", "list", "revoke"]); t.add_argument("name", nargs="?")
    st = sub.add_parser("status"); st.add_argument("--json", action="store_true"); st.add_argument("--fresh", action="store_true")
    la = sub.add_parser("launch"); la.add_argument("name"); la.add_argument("--no-open", action="store_true")
    ac = sub.add_parser("activity"); ac.add_argument("app", nargs="?"); ac.add_argument("--days", type=int, default=7)
    u = sub.add_parser("usage"); u.add_argument("--days", type=int, default=7)
    a = sub.add_parser("ask"); a.add_argument("prompt"); a.add_argument("--model", default="fast")
    n = sub.add_parser("notes"); n.add_argument("action", choices=["search", "read", "write", "ls"]); n.add_argument("target", nargs="?", default="")
    n.add_argument("--append", action="store_true"); n.add_argument("--limit", type=int, default=15)
    args = p.parse_args(argv)

    try:
        if args.cmd in (None, "help"):
            print(HELP)
        elif args.cmd == "serve":
            from .server import serve
            serve()
        elif args.cmd == "mcp":
            from .mcp_server import main as mcp_main
            mcp_main()
        elif args.cmd == "dashboard":
            subprocess.run(["/usr/bin/open", config.gateway_url() + "/"])
        elif args.cmd == "service":
            from . import service
            if args.action == "install":
                print(f"Installed {service.install()}; Jarvis now starts at login.")
            elif args.action == "uninstall":
                print("Removed." if service.uninstall() else "It wasn't installed.")
            elif args.action == "restart":
                service.restart(); print("Restarted.")
            else:
                print(service.state())
        elif args.cmd == "keys":
            return _keys(args)
        elif args.cmd == "token":
            if args.action in ("issue", "revoke") and not args.name:
                print("Name the pantheon, e.g. jarvis token issue heimdall", file=sys.stderr)
                return 2
            return _token(args)
        elif args.cmd == "status":
            return _status(args)
        elif args.cmd == "launch":
            from . import launcher, registry
            r = launcher.launch(registry.get(args.name), open_browser=not args.no_open)
            print(r["message"])
            return 0 if r["ok"] else 1
        elif args.cmd == "activity":
            from . import activity
            evs = activity.events(args.app, args.days)
            if not evs:
                print(f"No activity yet in {activity.root()}")
            for e in evs:
                extra = e.get("detail") or ", ".join(f"{k} {v}" for k, v in (e.get("counts") or {}).items())
                print(f"{e['local_time']}  {e['app']:9} {e.get('platform', ''):8} {e['event']:22} {extra}")
        elif args.cmd == "usage":
            from . import usage
            rows = usage.summary(args.days)
            if not rows:
                print("No LLM calls yet.")
            for r in rows:
                print(f"{r['pantheon']:12} {r['model']:22} {r['calls']:5} calls  in {r['input_tokens']:>9,}  out {r['output_tokens']:>8,}  errors {r['errors']}")
        elif args.cmd == "ask":
            from .client import Jarvis
            print(Jarvis("jarvis-cli", token=tokens.issue_cli()).complete(args.prompt, model=args.model))
        elif args.cmd == "notes":
            return _notes(args)
    except (KeyError, ValueError, LookupError, RuntimeError) as e:
        print(f"jarvis: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
