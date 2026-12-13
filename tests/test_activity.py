import json
from datetime import datetime, timedelta, timezone

from jarvis import activity, registry, status


def _write(root, app, device, events, snapshot=None):
    folder = root / "activity" / app
    folder.mkdir(parents=True, exist_ok=True)
    by_month = {}
    for e in events:
        by_month.setdefault(e["ts"][:7], []).append(e)
    for month, evs in by_month.items():
        (folder / f"{device}-{month}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in evs) + "not json\n")
    if snapshot:
        (root / "state" / app).mkdir(parents=True, exist_ok=True)
        (root / "state" / app / f"{device}.json").write_text(json.dumps(snapshot))


def _ts(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_feed_merges_devices(jarvis_home, monkeypatch):
    root = jarvis_home["tmp"] / "feed"
    (jarvis_home["home"] / "config.toml").write_text(
        (jarvis_home["home"] / "config.toml").read_text() + f'\n[activity]\ndir = "{root}"\n')
    _write(root, "quartz", "aaaa1111", [
        {"v": 1, "ts": _ts(hours=3), "app": "quartz", "platform": "iOS", "event": "event.created", "detail": "Lisbon"},
        {"v": 1, "ts": _ts(days=40), "app": "quartz", "platform": "iOS", "event": "event.created", "detail": "old"},
    ], {"lastOpened": _ts(hours=3), "platform": "iOS", "deviceName": "iPhone", "counts": {"upcoming": 3},
        "updated": _ts(hours=3), "lastEventAt": _ts(hours=3)})
    _write(root, "quartz", "bbbb2222", [
        {"v": 1, "ts": _ts(hours=1), "app": "quartz", "platform": "macOS", "event": "app.opened"},
    ], {"lastOpened": _ts(hours=1), "lastSynced": _ts(hours=2), "platform": "macOS", "deviceName": "Mac",
        "counts": {"upcoming": 4}, "updated": _ts(hours=1), "lastEventAt": _ts(hours=1)})

    evs = activity.events("quartz", days=14)
    assert [e["event"] for e in evs] == ["app.opened", "event.created"]
    assert activity.apps() == ["quartz"]

    s = activity.summary("quartz")
    assert s["counts"] == {"upcoming": 4}                   # newest snapshot wins
    assert [d["platform"] for d in s["devices"]] == ["macOS", "iOS"]
    assert s["last_synced"] and s["last_opened"] and s["recent"][1]["detail"] == "Lisbon"
    assert activity.summary("slate") is None

    monkeypatch.setattr("jarvis.runner.app_path", lambda b: "/Applications/Quartz.app")
    st = status.one(registry.get("quartz"), fresh=True)
    assert st["feed"] is True and st["counts"] == {"upcoming": 4}


def test_mcp_tool_masks(jarvis_home):
    import asyncio
    from jarvis.mcp_server import build
    root = jarvis_home["tmp"] / "feed"
    (jarvis_home["home"] / "config.toml").write_text(
        (jarvis_home["home"] / "config.toml").read_text() + f'\n[activity]\ndir = "{root}"\n')
    _write(root, "mica", "cccc3333", [
        {"v": 1, "ts": _ts(minutes=5), "app": "mica", "platform": "iOS", "event": "changes.sent",
         "detail": "Paid $1,234.00 to card 4111111111111234"},
    ])
    out = asyncio.run(build().call_tool("stone_activity", {"app": "mica"})).content[0].text
    assert "changes.sent" in out and "1,234" not in out and "4111" not in out
