import json

import httpx
import pytest
from fastapi.testclient import TestClient

from openellie.api import create_app
from openellie.config import ConfigError, Settings
from openellie.nim import NimClient

TOKEN = "t" * 40


def make_client(handler=None, with_nim=True) -> TestClient:
    nim = None
    if with_nim:
        nim = NimClient(
            "nvapi-KEYKEYKEYKEY",
            "https://example.test/v1",
            "m",
            transport=httpx.MockTransport(
                handler
                or (
                    lambda r: httpx.Response(
                        200,
                        content=(
                            b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'
                        ),
                    )
                )
            ),
        )
    return TestClient(base_url="http://127.0.0.1:8787", app=create_app(Settings(), TOKEN, nim))


def auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def test_health_is_open_and_minimal():
    r = make_client().get("/health")
    assert r.status_code == 200
    assert set(r.json()) == {"status", "version", "model_configured", "telegram_configured"}


def test_docs_are_disabled():
    c = make_client()
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 404


def test_chat_requires_token():
    c = make_client()
    assert c.post("/v1/chat", json={"message": "x"}).status_code == 401
    assert c.post("/v1/chat", json={"message": "x"}, headers=auth("wrong")).status_code == 401


def test_chat_streams_sse():
    r = make_client().post("/v1/chat", json={"message": "hello"}, headers=auth())
    assert r.status_code == 200
    assert 'data: {"delta": "hi"}' in r.text
    assert "data: [DONE]" in r.text


def test_chat_without_key_is_503():
    r = make_client(with_nim=False).post("/v1/chat", json={"message": "x"}, headers=auth())
    assert r.status_code == 503


def test_chat_rejects_oversized_and_empty():
    c = make_client()
    big = "a" * (Settings().max_message_chars + 1)
    assert c.post("/v1/chat", json={"message": big}, headers=auth()).status_code == 413
    assert c.post("/v1/chat", json={"message": ""}, headers=auth()).status_code == 422


def test_foreign_origin_is_blocked_even_with_token():
    r = make_client().post(
        "/v1/chat",
        json={"message": "x"},
        headers={**auth(), "Origin": "https://evil.example"},
    )
    assert r.status_code == 403


def test_upstream_error_is_sent_as_sse_error_event():
    r = make_client(lambda req: httpx.Response(401)).post(
        "/v1/chat", json={"message": "x"}, headers=auth()
    )
    assert "event: error" in r.text
    assert "rejected" in json.loads(r.text.split("data: ")[1])["error"]


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "example.com"])
def test_public_bind_is_refused(host, monkeypatch):
    monkeypatch.delenv("OPENELLIE_ALLOW_PUBLIC_BIND", raising=False)
    with pytest.raises(ConfigError):
        Settings(host=host).validate()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_bind_is_allowed(host):
    Settings(host=host).validate()


def test_telegram_admin_routes_need_token(tmp_path):
    from openellie.allowlist import Allowlist

    allow = Allowlist(tmp_path / "a.json")
    c = TestClient(
        base_url="http://127.0.0.1:8787", app=create_app(Settings(), TOKEN, None, allowlist=allow)
    )
    assert c.get("/v1/telegram/pending").status_code == 401
    assert c.post("/v1/telegram/allow", json={"user_id": 5}).status_code == 401
    assert c.delete("/v1/telegram/allow/5").status_code == 401


def test_telegram_allow_flow(tmp_path):
    from openellie.allowlist import Allowlist

    allow = Allowlist(tmp_path / "a.json")
    allow.note_pending(7, "Sam", "sam")
    c = TestClient(
        base_url="http://127.0.0.1:8787", app=create_app(Settings(), TOKEN, None, allowlist=allow)
    )
    assert c.get("/v1/telegram/pending", headers=auth()).json()["pending"][0]["user_id"] == 7
    assert c.post("/v1/telegram/allow", json={"user_id": 7}, headers=auth()).status_code == 200
    assert c.get("/v1/telegram/allowed", headers=auth()).json() == {"allowed": [7]}
    assert c.get("/v1/telegram/pending", headers=auth()).json() == {"pending": []}
    assert c.delete("/v1/telegram/allow/7", headers=auth()).json() == {"removed": True}
    assert allow.allowed() == []
    bad = c.post("/v1/telegram/allow", json={"user_id": -1}, headers=auth())
    assert bad.status_code == 422
