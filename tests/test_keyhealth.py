import io
import urllib.error
from datetime import date, timedelta

import httpx
import pytest
from starlette.testclient import TestClient

from jarvis import gateway, keyhealth, server, tokens


def test_classify():
    assert keyhealth.classify(401) == "invalid"
    assert keyhealth.classify(403, "forbidden") == "invalid"
    assert keyhealth.classify(400, '{"message":"Your credit balance is too low"}') == "billing"
    assert keyhealth.classify(429, '{"code":"insufficient_quota"}') == "billing"
    assert keyhealth.classify(429, "rate limited") is None
    assert keyhealth.classify(500) is None


def _urlopen_ok(req, timeout=None):
    return io.BytesIO(b"{}")


def test_check_ok_and_expiry_warning(monkeypatch):
    monkeypatch.setattr(keyhealth.urllib.request, "urlopen", _urlopen_ok)
    assert keyhealth.check("anthropic")["ok"] is True
    keyhealth.set_expiry("anthropic", (date.today() + timedelta(days=10)).isoformat())
    h = keyhealth.check("anthropic")
    assert h["ok"] is True and h["kind"] == "expiring" and "10 days" in h["message"]
    assert keyhealth.summary()["anthropic"]["state"] == "warn"
    keyhealth.set_expiry("anthropic", (date.today() - timedelta(days=1)).isoformat())
    assert keyhealth.check("anthropic")["kind"] == "expired"
    assert keyhealth.summary()["anthropic"]["state"] == "bad"
    with pytest.raises(ValueError):
        keyhealth.set_expiry("anthropic", "next june")


def test_check_rejected_key(monkeypatch):
    def reject(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":"invalid x-api-key"}'))
    monkeypatch.setattr(keyhealth.urllib.request, "urlopen", reject)
    h = keyhealth.check("openai")
    assert h["ok"] is False and h["kind"] == "invalid" and "jarvis keys set openai" in h["message"]


def test_check_missing_key(monkeypatch):
    monkeypatch.delenv("JARVIS_KEY_OPENAI")
    monkeypatch.setattr("jarvis.keystore.SECURITY", "/usr/bin/false")
    assert keyhealth.check("openai")["kind"] == "missing"


def test_alerts_dedupe_and_write_vault_note(jarvis_home):
    assert keyhealth.alert("anthropic", "invalid", "bad key") is True
    assert keyhealth.alert("anthropic", "invalid", "bad key") is False   # within 12h
    assert keyhealth.alert("anthropic", "billing", "no credit") is True  # different problem
    note = (jarvis_home["vault"] / "Claude/Jarvis/Key alerts.md").read_text()
    assert note.count("\n") == 2 and "bad key" in note
    keyhealth.key_saved("anthropic")  # a new key resets alerts
    assert keyhealth.alert("anthropic", "invalid", "bad key") is True


def test_fix_script_and_open_fix():
    r = keyhealth.open_fix("anthropic", "invalid")
    assert r["page"] == keyhealth.KEY_PAGES["anthropic"] and r["opened"] is False
    script = open(r["script"]).read()
    assert "keys set anthropic" in script and "keys check anthropic" in script
    assert keyhealth.open_fix("openai", "billing")["page"] == keyhealth.BILLING_PAGES["openai"]


def _app(monkeypatch, handler):
    monkeypatch.setattr(gateway, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return TestClient(server.app(), base_url="http://127.0.0.1:8777")


def test_gateway_gives_clear_error_then_recovers(monkeypatch):
    state = {"status": 401}

    def provider(request):
        if state["status"] == 401:
            return httpx.Response(401, json={"type": "error", "error": {"message": "invalid x-api-key"}})
        return httpx.Response(200, json={"content": [], "usage": {"input_tokens": 1, "output_tokens": 1}})

    app = _app(monkeypatch, provider)
    tok = tokens.issue("midas")
    r = app.post("/anthropic/v1/messages", headers={"x-api-key": tok}, json={"model": "fast", "messages": []})
    assert r.status_code == 401
    assert r.json()["error"]["message"].startswith("Jarvis: the Anthropic key was rejected")
    assert keyhealth.summary()["anthropic"]["state"] == "bad"
    state["status"] = 200
    assert app.post("/anthropic/v1/messages", headers={"x-api-key": tok},
                    json={"model": "fast", "messages": []}).status_code == 200
    assert keyhealth.summary()["anthropic"]["state"] == "ok"


def test_gateway_billing_error(monkeypatch):
    app = _app(monkeypatch, lambda req: httpx.Response(429, json={"error": {"code": "insufficient_quota"}}))
    tok = tokens.issue("heimdall")
    r = app.post("/openai/v1/chat/completions", headers={"authorization": f"Bearer {tok}"},
                 json={"model": "gpt-4o-mini", "messages": []})
    assert r.status_code == 429 and "billing" in r.json()["error"]["message"]


def test_gateway_passes_other_errors_through(monkeypatch):
    app = _app(monkeypatch, lambda req: httpx.Response(400, json={"error": {"message": "max_tokens required"}}))
    tok = tokens.issue("midas")
    r = app.post("/anthropic/v1/messages", headers={"x-api-key": tok}, json={"model": "fast", "messages": []})
    assert r.status_code == 400 and r.json()["error"]["message"] == "max_tokens required"


def test_fix_endpoint_needs_header(monkeypatch):
    app = _app(monkeypatch, lambda req: httpx.Response(200))
    assert app.post("/api/keys/anthropic/fix").status_code == 403
    r = app.post("/api/keys/anthropic/fix", headers={"x-jarvis": "1"})
    assert r.status_code == 200 and r.json()["page"].startswith("https://")


def test_client_direct_clear_error(monkeypatch):
    from jarvis import client

    def fake_post(url, headers, body, timeout):
        raise client.JarvisError('HTTP 401: {"error":"invalid"}', 401)

    monkeypatch.setattr(client, "_post", fake_post)
    with pytest.raises(client.JarvisError, match="Anthropic key was rejected"):
        client.Jarvis("midas", token=None, url="http://127.0.0.1:1").complete("hi")
