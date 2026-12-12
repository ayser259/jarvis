import json

import pytest

from jarvis import config, mask, obsidian, registry, tokens, usage


def test_aliases_and_forced_model():
    cfg = config.load()
    assert config.resolve_model(cfg, "heimdall", "fast") == "claude-haiku-5-5"
    assert config.resolve_model(cfg, "heimdall", "gpt-4o-mini") == "gpt-4o-mini"
    assert config.resolve_model(cfg, "heimdall", None) == "claude-haiku-5-5"
    assert config.resolve_model(cfg, "forced", "gpt-4o-mini") == "claude-opus-5-5"
    assert config.provider_for("claude-sonnet-5-5") == "anthropic"
    assert config.provider_for("gemini-2.5-flash") == "gemini"
    assert config.provider_for("gpt-4o-mini") == "openai"


def test_tokens_hashed_and_replaced(jarvis_home):
    t1 = tokens.issue("heimdall")
    assert tokens.lookup(t1) == "heimdall"
    assert t1 not in (jarvis_home["home"] / "tokens.json").read_text()
    t2 = tokens.issue("heimdall")
    assert tokens.lookup(t1) is None and tokens.lookup(t2) == "heimdall"
    assert tokens.revoke("heimdall") and tokens.lookup(t2) is None
    assert tokens.lookup("nonsense") is None and tokens.lookup(None) is None


def test_usage_today():
    usage.record("midas", "anthropic", "claude-haiku-5-5", 10, 5, 200, 30)
    usage.record("midas", "anthropic", "claude-haiku-5-5", 1, 1, 500, 30)
    assert usage.today("midas") == (2, 17)
    (row,) = usage.summary()
    assert row["calls"] == 2 and row["errors"] == 1


def test_mask():
    s = "I-485 IOE1234567890, A-123-456-789, card 4111 1111 1111 1234, SSN 123-45-6789, me@x.com"
    out = mask.mask(s)
    for secret in ("1234567890", "456", "4111", "6789", "me@x.com"):
        assert secret not in out
    assert "IOE•••••••890" in out and "••••1234" in out
    assert mask.mask("Book $12,345.67, up 4.2% on 2026-12-04") == "Book $•••, up 4.2% on 2026-12-04"
    assert "$12,345.67" in mask.mask("Book $12,345.67", show_amounts=True)


def test_obsidian_write_scope(jarvis_home):
    obsidian.write("Claude/Daily/today", "hello")
    assert (jarvis_home["vault"] / "Claude/Daily/today.md").read_text() == "hello"
    obsidian.write("Claude/Daily/today.md", "more", mode="append")
    assert obsidian.read("Claude/Daily/today.md") == "hello\nmore"
    for bad in ("command-center/Immigration.md", "Claude/../command-center/x.md", "../outside.md",
                "/etc/passwd", ".obsidian/app.json", "Claudette/x.md"):
        with pytest.raises(obsidian.VaultError):
            obsidian.write(bad, "nope")
    assert "status: active" in (jarvis_home["vault"] / "command-center/Immigration.md").read_text()
    with pytest.raises(obsidian.VaultError):
        obsidian.write("Claude/Daily/today.md", "x", mode="create")


def test_obsidian_symlink_escape(jarvis_home):
    (jarvis_home["vault"] / "Claude" / "link").symlink_to(jarvis_home["vault"] / "command-center")
    with pytest.raises(obsidian.VaultError):
        obsidian.write("Claude/link/Immigration.md", "overwritten")


def test_obsidian_search_and_read():
    hits = obsidian.search("immigration active")
    assert hits and hits[0].path == "command-center/Immigration.md"
    assert "Immigration" in obsidian.read("command-center/Immigration.md")
    assert "command-center/" in obsidian.listdir("")


def test_registry_repo_manifest_overrides(jarvis_home):
    repo = jarvis_home["tmp"] / "roots" / "heimdall"
    repo.mkdir(parents=True)
    (repo / "jarvis.toml").write_text('name = "heimdall"\nstatus = "bin/status --json"\n')
    new = jarvis_home["tmp"] / "roots" / "newthing"
    new.mkdir()
    (new / "jarvis.toml").write_text('kind = "pantheon"\nport = 9000\n')
    entries = registry.load()
    h = entries["heimdall"]
    assert h.status == "bin/status --json" and h.port == 8765 and h.path == repo
    assert entries["newthing"].port == 9000 and "midas" in entries


def test_status_contract_file(jarvis_home):
    from jarvis import status
    repo = jarvis_home["tmp"] / "roots" / "demo"
    repo.mkdir(parents=True)
    (repo / "jarvis.toml").write_text('kind = "pantheon"\n')
    (jarvis_home["home"] / "status").mkdir()
    (jarvis_home["home"] / "status" / "demo.json").write_text(
        json.dumps({"ok": True, "summary": "All good", "needs_attention": ["renew passport"]}))
    s = status.one(registry.get("demo"), fresh=True)
    assert s["ok"] is True and s["summary"] == "All good" and s["needs_attention"] == ["renew passport"]
    assert s["last_run"]
