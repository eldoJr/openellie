import json

import httpx
from fastapi.testclient import TestClient

from openellie.api import CSP, WEB_CHAT_ID, create_app
from openellie.audit import AuditLog
from openellie.config import Settings
from openellie.memory import Memory
from openellie.nim import NimClient

TOKEN = "t" * 40
H = {"Authorization": f"Bearer {TOKEN}"}


def sse_ok(text="Hello from Ellie"):
    body = ('data: {"choices":[{"delta":{"content":"' + text + '"}}]}\n\ndata: [DONE]\n\n').encode()
    return httpx.Response(200, content=body)


def build(tmp_path=None, with_ui=False, nim_ok=True):
    nim = NimClient(
        "nvapi-KEYKEYKEYKEY",
        "https://example.test/v1",
        "m",
        max_retries=0,
        transport=httpx.MockTransport(lambda r: sse_ok() if nim_ok else httpx.Response(403)),
    )
    ui_dir = None
    if with_ui:
        ui_dir = tmp_path / "ui"
        ui_dir.mkdir()
        (ui_dir / "index.html").write_text("<!doctype html><title>ui</title>")
    memory, audit = Memory(None), AuditLog(None)
    app = create_app(Settings(), TOKEN, nim, audit=audit, memory=memory, ui_dir=ui_dir)
    client = TestClient(app, base_url="http://127.0.0.1:8787")
    return client, memory, audit


def test_ping_checks_token():
    c, _, _ = build()
    assert c.get("/v1/ping").status_code == 401
    assert c.get("/v1/ping", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/v1/ping", headers=H).json() == {"ok": True}


def test_foreign_host_header_is_rejected_dns_rebinding():
    c, _, _ = build()
    r = c.get("/health", headers={"Host": "evil.example:8787"})
    assert r.status_code == 400
    assert c.get("/health", headers={"Host": "localhost:8787"}).status_code == 200
    assert c.get("/health", headers={"Host": "[::1]:8787"}).status_code == 200


def test_own_origin_is_allowed_but_other_origins_are_not():
    c, _, _ = build()
    own = {**H, "Origin": "http://127.0.0.1:8787"}
    assert c.get("/v1/ping", headers=own).status_code == 200
    other = {**H, "Origin": "http://127.0.0.1:9999"}
    assert c.get("/v1/ping", headers=other).status_code == 403


def test_security_headers_and_no_store_on_api():
    c, _, _ = build()
    r = c.get("/v1/ping", headers=H)
    assert r.headers["content-security-policy"] == CSP
    assert "script-src 'self'" in CSP and "unsafe-inline" not in CSP.split("style-src")[0]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"


def test_web_chat_keeps_history_and_audits_without_text():
    c, memory, audit = build()
    r = c.post("/v1/chat", json={"message": "private question"}, headers=H)
    assert "Hello from Ellie" in r.text
    hist = c.get("/v1/chat/history", headers=H).json()["messages"]
    assert hist == [
        {"role": "user", "content": "private question"},
        {"role": "assistant", "content": "Hello from Ellie"},
    ]
    assert memory.history(WEB_CHAT_ID, 10, 1000)
    events = audit.recent()
    assert events[0]["kind"] == "web_reply" and "private question" not in str(events)


def test_failed_web_chat_is_not_stored():
    c, memory, _ = build(nim_ok=False)
    r = c.post("/v1/chat", json={"message": "x"}, headers=H)
    assert "event: error" in r.text
    assert memory.history(WEB_CHAT_ID, 10, 1000) == []


def test_clear_web_history():
    c, _memory, audit = build()
    c.post("/v1/chat", json={"message": "x"}, headers=H)
    assert c.delete("/v1/chat/history", headers=H).json() == {"removed": 2}
    assert c.get("/v1/chat/history", headers=H).json() == {"messages": []}
    assert audit.recent()[0]["kind"] == "web_history_reset"


def test_history_routes_need_token():
    c, _, _ = build()
    assert c.get("/v1/chat/history").status_code == 401
    assert c.delete("/v1/chat/history").status_code == 401


def test_ui_is_served_and_api_routes_still_win(tmp_path):
    c, _, _ = build(tmp_path, with_ui=True)
    page = c.get("/")
    assert page.status_code == 200 and "<title>ui</title>" in page.text
    assert page.headers["content-security-policy"] == CSP
    assert c.get("/v1/ping").status_code == 401  # not shadowed by the static mount
    assert c.get("/health").json()["status"] == "ok"


def test_web_chat_falls_back_when_the_fast_model_is_down():
    from openellie.config import Settings as S

    def handler(request):
        import json as j

        model = j.loads(request.content)["model"]
        if model == S().model:
            return httpx.Response(503, headers={"retry-after": "0"})
        return sse_ok("from the heavy model")

    nim = NimClient(
        "nvapi-KEYKEYKEYKEY",
        "https://example.test/v1",
        "m",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )
    audit = AuditLog(None)
    c = TestClient(
        create_app(Settings(), TOKEN, nim, audit=audit, memory=Memory(None)),
        base_url="http://127.0.0.1:8787",
    )
    r = c.post("/v1/chat", json={"message": "hi"}, headers=H)
    deltas = [
        json.loads(line[6:])["delta"] for line in r.text.splitlines() if line.startswith("data: {")
    ]
    assert "from the heavy model" in "".join(deltas)
    assert "model_fallback" in [e["kind"] for e in audit.recent()]
