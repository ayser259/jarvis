import pytest


@pytest.fixture(autouse=True)
def jarvis_home(tmp_path, monkeypatch):
    """Every test gets its own ~/.jarvis, fake provider keys and a temp vault."""
    home = tmp_path / "jarvis"
    vault = tmp_path / "vault"
    (vault / "Claude").mkdir(parents=True)
    (vault / "command-center").mkdir()
    (vault / "command-center" / "Immigration.md").write_text("# Immigration\nstatus: active\nReceipt IOE1234567890\n")
    home.mkdir()
    (home / "config.toml").write_text(
        f'[obsidian]\nvault = "{vault}"\n[registry]\nroots = ["{tmp_path / "roots"}"]\n'
        '[pantheons.heimdall]\ndaily_requests = 2\n'
        '[pantheons.forced]\nmodel = "best"\n'
    )
    monkeypatch.setenv("JARVIS_HOME", str(home))
    monkeypatch.setenv("JARVIS_KEY_ANTHROPIC", "sk-ant-real")
    monkeypatch.setenv("JARVIS_KEY_OPENAI", "sk-openai-real")
    monkeypatch.delenv("JARVIS_URL", raising=False)
    monkeypatch.setenv("JARVIS_NO_UI", "1")  # no dialogs, notifications or browser tabs in tests
    return {"home": home, "vault": vault, "tmp": tmp_path}
