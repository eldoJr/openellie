import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from openellie.api import create_app
from openellie.approvals import ApprovalCenter
from openellie.audit import AuditLog
from openellie.config import Settings
from openellie.memory import Memory
from openellie.nim import NimClient
from openellie.persona import Persona
from openellie.router import ModelRouter
from openellie.webchat import BUSY, WEB_CHAT_ID, WebChat

from .test_actions_bot import sse_text, sse_tool
from .test_api import TOKEN, auth

WRITE = {"path": "note.txt", "content": "hello from the web"}


def scripted_nim(script):
    queue = list(script)
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, content=queue.pop(0) if queue else sse_text("(end)"))

    nim = NimClient(
        "nvapi-KEYKEYKEYKEY",
        "https://example.test/v1",
        "m",
        max_retries=0,
        transport=httpx.MockTransport(handler),
    )
    return nim, requests


def make_chat(tmp_path, script, *, timeout_s=5.0, settings=None, memory=None):
    settings = settings or Settings(confirm_timeout_s=timeout_s)
    nim, requests = scripted_nim(script)
    audit = AuditLog(None)
    center = ApprovalCenter(settings.confirm_timeout_s)
    chat = WebChat(
        settings,
        ModelRouter(nim, settings, audit),
        center,
        memory=memory or Memory(None),
        audit=audit,
        persona=Persona(None),
        workspace=tmp_path / "workspace",
    )
    return chat, center, audit, requests


def parse(raw: str) -> tuple[str, object]:
    kind, data = "message", ""
    for line in raw.strip().split("\n"):
        if line.startswith("event: "):
            kind = line[7:]
        elif line.startswith("data: "):
            data = line[6:]
    return kind, (data if data == "[DONE]" else json.loads(data))


async def collect(stream, answer=None):
    """Read the whole stream. `answer(event)` runs for each approval request."""
    events = []
    async for raw in stream:
        kind, data = parse(raw)
        events.append((kind, data))
        if kind == "approval" and answer is not None:
            answer(data)
    return events


async def test_an_approved_action_runs_and_the_stream_shows_each_step(tmp_path):
    chat, center, _, _ = make_chat(tmp_path, [sse_tool("write_file", WRITE), sse_text("Saved it.")])
    events = await collect(chat.stream("save a note"), lambda a: center.decide(a["id"], True))
    kinds = [k for k, _ in events]
    assert kinds == ["tool", "approval", "approval_done", "tool", "message", "message"]
    approval = events[1][1]
    assert approval["tool"] == "write_file"
    assert "note.txt" in approval["description"]
    assert "hello from the web" in approval["detail"]  # the full content is shown
    assert approval["tainted"] is False and approval["expires_in"] > 0
    assert events[2][1] == {"id": approval["id"], "outcome": "approved"}
    assert events[0][1] == {"name": "write_file", "phase": "start"}
    assert events[3][1] == {"name": "write_file", "phase": "ok"}
    assert events[4][1] == {"delta": "Saved it."} and events[5][1] == "[DONE]"
    assert (tmp_path / "workspace" / "note.txt").read_text() == "hello from the web"
    assert center.pending() == []


async def test_a_cancelled_action_does_not_run(tmp_path):
    chat, center, _, requests = make_chat(
        tmp_path, [sse_tool("write_file", WRITE), sse_text("OK, I did not save it.")]
    )
    events = await collect(chat.stream("save a note"), lambda a: center.decide(a["id"], False))
    assert ("approval_done", {"id": events[1][1]["id"], "outcome": "cancelled"}) in events
    assert ("tool", {"name": "write_file", "phase": "declined"}) in events
    assert not (tmp_path / "workspace" / "note.txt").exists()
    assert "NOT done" in requests[1]["messages"][-1]["content"]


async def test_an_unanswered_action_expires_as_no(tmp_path):
    chat, _, _, _ = make_chat(
        tmp_path, [sse_tool("write_file", WRITE), sse_text("Not saved.")], timeout_s=0.05
    )
    events = await collect(chat.stream("save a note"))
    assert any(k == "approval_done" and d["outcome"] == "expired" for k, d in events)
    assert not (tmp_path / "workspace" / "note.txt").exists()


async def test_an_answer_cannot_be_given_twice_or_to_an_unknown_id(tmp_path):
    chat, center, _, _ = make_chat(tmp_path, [sse_tool("write_file", WRITE), sse_text("ok")])
    results = []

    def answer(approval):
        results.append(center.decide(approval["id"], True))
        results.append(center.decide(approval["id"], False))
        results.append(center.decide("not-a-real-id", True))

    await collect(chat.stream("save"), answer)
    assert results == ["ok", "unknown", "unknown"]
    assert (tmp_path / "workspace" / "note.txt").exists()


async def test_closing_the_stream_withdraws_its_question_and_frees_the_chat(tmp_path):
    chat, center, _, _ = make_chat(tmp_path, [sse_tool("write_file", WRITE)])
    stream = chat.stream("save")
    async for raw in stream:
        if parse(raw)[0] == "approval":
            break
    assert len(center.pending()) == 1
    await stream.aclose()  # the tab closed, or Stop was pressed
    assert center.pending() == []
    assert not (tmp_path / "workspace" / "note.txt").exists()
    assert ("message", "[DONE]") in await collect(chat.stream("hello again"))


async def test_a_second_message_waits_its_turn(tmp_path):
    chat, center, _, _ = make_chat(tmp_path, [sse_tool("write_file", WRITE), sse_text("ok")])
    first = chat.stream("save")
    async for raw in first:
        if parse(raw)[0] == "approval":
            approval_id = parse(raw)[1]["id"]
            break
    second = await collect(chat.stream("another question"))
    assert second == [("error", {"error": BUSY})]
    center.decide(approval_id, True)
    rest = [parse(raw) async for raw in first]
    assert rest[-1] == ("message", "[DONE]")


async def test_taint_from_recent_history_carries_into_web_actions(tmp_path):
    memory = Memory(None)
    memory.add_exchange(WEB_CHAT_ID, "read this page", "It says hello.", tainted=True)
    chat, center, _, _ = make_chat(
        tmp_path,
        [sse_tool("search_memory", {"query": "dentist"}), sse_tool("write_file", WRITE)],
        memory=memory,
    )
    seen = []

    def answer(approval):
        seen.append(approval)
        center.decide(approval["id"], False)

    await collect(chat.stream("save it"), answer)
    assert seen and seen[0]["tainted"] is True


async def test_tool_events_never_carry_arguments_or_results(tmp_path):
    secret = {"path": "secret-name.txt", "content": "top secret text"}
    chat, center, _, _ = make_chat(tmp_path, [sse_tool("write_file", secret), sse_text("done")])
    events = await collect(chat.stream("save"), lambda a: center.decide(a["id"], True))
    for kind, data in events:
        if kind == "tool":
            assert set(data) == {"name", "phase"}
            assert "secret" not in json.dumps(data)


def test_web_chat_offers_no_reminder_tools_and_needs_a_workspace(tmp_path):
    chat, *_ = make_chat(tmp_path, [])
    assert "write_file" in chat.tools
    assert not {"set_reminder", "list_reminders", "cancel_reminder"} & set(chat.tools)
    nim, _ = scripted_nim([])
    settings = Settings()
    no_workspace = WebChat(
        settings,
        ModelRouter(nim, settings, AuditLog(None)),
        ApprovalCenter(1),
        memory=Memory(None),
        audit=AuditLog(None),
        persona=Persona(None),
    )
    assert no_workspace.agent is None and no_workspace.tools == []


def test_web_chat_tools_can_be_switched_off(tmp_path):
    chat, *_ = make_chat(tmp_path, [], settings=Settings(tools_enabled=False))
    assert chat.agent is None


def api_client(tmp_path, script=()):
    nim, _ = scripted_nim(list(script))
    app = create_app(Settings(), TOKEN, nim, workspace=tmp_path / "workspace")
    return TestClient(base_url="http://127.0.0.1:8787", app=app)


def test_approval_endpoints_need_the_token(tmp_path):
    c = api_client(tmp_path)
    assert c.get("/v1/approvals").status_code == 401
    assert c.post("/v1/approvals/abc", json={"approve": True}).status_code == 401
    assert c.get("/v1/status").status_code == 401


def test_answering_an_unknown_approval_is_a_404(tmp_path):
    c = api_client(tmp_path)
    assert c.get("/v1/approvals", headers=auth()).json() == {"approvals": []}
    r = c.post("/v1/approvals/abc", json={"approve": True}, headers=auth())
    assert r.status_code == 404
    bad = c.post("/v1/approvals/abc", json={"approve": "yes please"}, headers=auth())
    assert bad.status_code == 422


def test_status_lists_what_the_web_chat_can_do(tmp_path):
    body = api_client(tmp_path).get("/v1/status", headers=auth()).json()
    assert body["model"] and body["heavy_model"]
    assert "write_file" in body["tools"] and "set_reminder" not in body["tools"]
    assert body["pending_approvals"] == 0
    assert body["telegram"] is False and body["code_sandbox"] is False


def test_api_chat_streams_an_approval_and_its_outcome(tmp_path):
    settings = Settings(confirm_timeout_s=0.2)
    nim, _ = scripted_nim([sse_tool("write_file", WRITE), sse_text("Not saved.")])
    app = create_app(settings, TOKEN, nim, workspace=tmp_path / "workspace")
    c = TestClient(base_url="http://127.0.0.1:8787", app=app)
    r = c.post("/v1/chat", json={"message": "save a note"}, headers=auth())
    assert r.status_code == 200
    assert "event: approval\n" in r.text and '"outcome": "expired"' in r.text
    assert r.text.rstrip().endswith("data: [DONE]")


async def test_an_approval_waits_for_the_answer_not_a_fixed_delay(tmp_path):
    chat, center, _, _ = make_chat(tmp_path, [sse_tool("write_file", WRITE), sse_text("ok")])

    async def answer_later(approval_id):
        await asyncio.sleep(0.05)
        center.decide(approval_id, True)

    tasks = []
    events = await collect(
        chat.stream("save"), lambda a: tasks.append(asyncio.create_task(answer_later(a["id"])))
    )
    assert ("approval_done", {"id": events[1][1]["id"], "outcome": "approved"}) in events
