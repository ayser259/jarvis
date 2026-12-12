import json

import httpx
import pytest
from starlette.testclient import TestClient

from jarvis import gateway, server, tokens, usage

SEEN = []


class Chunks(httpx.AsyncByteStream):
    """A real stream (like a provider's SSE) rather than pre-read content."""

    def __init__(self, data: bytes, size: int = 37):
        self.parts = [data[i:i + size] for i in range(0, len(data), size)]

    async def __aiter__(self):
        for p in self.parts:
            yield p


def fake_provider(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    SEEN.append({"url": str(request.url), "headers": dict(request.headers), "body": body})
    if body.get("stream"):
        sse = (
            b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":12,"output_tokens":1}}}\n\n'
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"text":"hi"}}\n\n'
            b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":7}}\n\n'
        )
        return httpx.Response(200, stream=Chunks(sse), headers={"content-type": "text/event-stream"})
    if "chat/completions" in str(request.url):
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}],
                                         "usage": {"prompt_tokens": 3, "completion_tokens": 4}})
    return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}],
                                     "usage": {"input_tokens": 5, "output_tokens": 6}})


@pytest.fixture
def app(monkeypatch):
    SEEN.clear()
    monkeypatch.setattr(gateway, "_client", httpx.AsyncClient(transport=httpx.MockTransport(fake_provider)))
    return TestClient(server.app(), base_url="http://127.0.0.1:8777")


def test_rejects_unknown_token(app):
    r = app.post("/anthropic/v1/messages", headers={"x-api-key": "sk-ant-real"}, json={"model": "fast"})
    assert r.status_code == 401 and r.json()["type"] == "error"
    assert not SEEN


def test_anthropic_passthrough_swaps_key_and_logs(app):
    tok = tokens.issue("midas")
    r = app.post("/anthropic/v1/messages", headers={"x-api-key": tok, "anthropic-version": "2023-06-01"},
                 json={"model": "fast", "max_tokens": 10, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200 and r.headers["x-jarvis-model"] == "claude-haiku-5-5"
    sent = SEEN[0]
    assert sent["url"] == "https://api.anthropic.com/v1/messages"
    assert sent["headers"]["x-api-key"] == "sk-ant-real" and sent["body"]["model"] == "claude-haiku-5-5"
    assert usage.today("midas") == (1, 11)


def test_openai_route_picks_provider_by_model(app):
    tok = tokens.issue("heimdall")
    h = {"authorization": f"Bearer {tok}"}
    app.post("/openai/v1/chat/completions", headers=h, json={"model": "gpt-4o-mini", "messages": []})
    app.post("/openai/v1/chat/completions", headers=h, json={"model": "smart", "messages": []})
    assert SEEN[0]["url"] == "https://api.openai.com/v1/chat/completions"
    assert SEEN[0]["headers"]["authorization"] == "Bearer sk-openai-real"
    assert SEEN[1]["url"] == "https://api.anthropic.com/v1/chat/completions"
    assert SEEN[1]["headers"]["authorization"] == "Bearer sk-ant-real"
    assert usage.today("heimdall") == (2, 14)


def test_daily_limit(app):
    tok = tokens.issue("heimdall")  # conftest sets daily_requests = 2
    h = {"authorization": f"Bearer {tok}"}
    codes = [app.post("/openai/v1/chat/completions", headers=h, json={"model": "fast", "messages": []}).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]


def test_streaming_usage(app):
    tok = tokens.issue("midas")
    with app.stream("POST", "/anthropic/v1/messages", headers={"x-api-key": tok},
                    json={"model": "fast", "stream": True, "messages": []}) as r:
        body = b"".join(r.iter_bytes())
    assert b"message_delta" in body
    assert usage.today("midas") == (1, 19)


def test_missing_key_is_clear(app, monkeypatch):
    monkeypatch.delenv("JARVIS_KEY_OPENAI")
    monkeypatch.setattr("jarvis.keystore.SECURITY", "/usr/bin/false")
    tok = tokens.issue("heimdall")
    r = app.post("/openai/v1/chat/completions", headers={"authorization": f"Bearer {tok}"},
                 json={"model": "gpt-4o-mini", "messages": []})
    assert r.status_code == 503 and "jarvis keys set openai" in r.json()["error"]["message"]


def test_local_only_and_csrf_guard(app):
    assert app.get("/health", headers={"host": "evil.example:8777"}).status_code == 403
    assert app.post("/api/launch/khnum").status_code == 403


def test_client_falls_back_to_direct(monkeypatch):
    from jarvis import client
    calls = []

    def fake_post(url, headers, body, timeout):
        calls.append((url, headers, body))
        return 200, {"content": [{"type": "text", "text": "direct"}], "usage": {"input_tokens": 1, "output_tokens": 2}}

    monkeypatch.setattr(client, "_post", fake_post)
    j = client.Jarvis("midas", token=None, url="http://127.0.0.1:1")
    assert j.complete("hi", model="smart") == "direct"
    url, headers, body = calls[0]
    assert url == client.ANTHROPIC_URL and headers["x-api-key"] == "sk-ant-real"
    assert body["model"] == "claude-sonnet-5-5"
    assert usage.today("midas") == (1, 3)


def test_client_uses_gateway_when_token_set(monkeypatch):
    from jarvis import client
    calls = []
    monkeypatch.setattr(client, "_post", lambda url, h, b, t: calls.append((url, h)) or (200, {"content": []}))
    client.Jarvis("midas", token="jv-x").messages(model="fast", messages=[])
    assert calls[0][0] == "http://127.0.0.1:8777/anthropic/v1/messages"
    assert calls[0][1] == {"authorization": "Bearer jv-x"}
