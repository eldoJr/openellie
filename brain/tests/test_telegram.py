import asyncio
import json
import logging

import httpx
import pytest

from openellie.allowlist import Allowlist
from openellie.config import Settings
from openellie.nim import NimClient
from openellie.telegram import (
    StreamingMessage,
    TelegramApiError,
    TelegramBot,
    TelegramClient,
)

TG_TOKEN = "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
OWNER = 111
STRANGER = 999


class FakeTelegram:
    """Stands in for api.telegram.org and records every call."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.nim_requests: list[dict] = []
        self.files: dict[str, bytes] = {}
        self.reported_size: dict[str, int] = {}
        self.updates: list[dict] = []
        self.fail_next: dict | None = None
        self._next_id = 1000

    def handler(self, request: httpx.Request) -> httpx.Response:
        if "/file/bot" in request.url.path:  # file download, not an API method
            path = request.url.path.split("/file/bot", 1)[1].split("/", 1)[1]
            self.calls.append(("download", {"path": path}))
            body = self.files.get(path)
            return httpx.Response(200, content=body) if body is not None else httpx.Response(404)
        method = request.url.path.rsplit("/", 1)[-1]
        if request.headers.get("content-type", "").startswith("multipart/"):
            params = {"multipart_bytes": len(request.content)}  # e.g. sendVoice uploads
        else:
            params = json.loads(request.content or b"{}")
        self.calls.append((method, params))
        if self.fail_next:
            body, self.fail_next = self.fail_next, None
            return httpx.Response(200, json=body)
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "ellie_bot"}})
        if method == "getFile":
            fid = params["file_id"]
            data = self.files.get(fid, b"")
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "file_id": fid,
                        "file_size": self.reported_size.get(fid, len(data)),
                        "file_path": fid,
                    },
                },
            )
        if method == "getUpdates":
            ups, self.updates = self.updates, []
            return httpx.Response(200, json={"ok": True, "result": ups})
        if method == "sendMessage":
            self._next_id += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self._next_id}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def sent(self, method: str) -> list[dict]:
        return [p for m, p in self.calls if m == method]


def sse(*deltas: str) -> bytes:
    body = "".join(
        "data: " + json.dumps({"choices": [{"delta": {"content": d}}]}) + "\n\n" for d in deltas
    )
    return (body + "data: [DONE]\n\n").encode()


def make(tmp_path, *deltas, nim_status=200, settings=None):
    fake = FakeTelegram()
    client = TelegramClient(TG_TOKEN, transport=httpx.MockTransport(fake.handler))
    nim = NimClient(
        "nvapi-KEYKEYKEYKEY",
        "https://example.test/v1",
        "m",
        max_retries=0,
        transport=httpx.MockTransport(
            lambda r: (
                fake.nim_requests.append(json.loads(r.content))
                or httpx.Response(nim_status, content=sse(*(deltas or ("Hi there",))))
            )
        ),
    )
    allow = Allowlist(tmp_path / "allow.json")
    allow.allow(OWNER)
    bot = TelegramBot(
        client, nim, allow, settings or Settings(), tmp_path, poll_timeout=0, edit_interval_s=0
    )
    return bot, fake, allow


def msg(user_id, text="hello", chat_type="private", update_id=1, **extra):
    return {
        "update_id": update_id,
        "message": {
            "chat": {"id": user_id, "type": chat_type},
            "from": {"id": user_id, "first_name": "Sam\x07", "username": "sam"},
            "text": text,
            **extra,
        },
    }


async def test_unknown_sender_gets_no_reply_and_is_listed_pending(tmp_path):
    bot, fake, allow = make(tmp_path)
    await bot.handle_update(msg(STRANGER))
    assert fake.sent("sendMessage") == []
    pending = allow.pending()
    assert pending == [{"user_id": STRANGER, "first_name": "Sam", "username": "sam"}]


async def test_approved_user_gets_streamed_reply(tmp_path):
    bot, fake, _ = make(tmp_path, "Hel", "lo")
    await bot.handle_update(msg(OWNER))
    sends, edits = fake.sent("sendMessage"), fake.sent("editMessageText")
    assert sends and sends[0]["chat_id"] == OWNER
    last = edits[-1]["text"] if edits else sends[-1]["text"]
    assert last == "Hello"
    assert fake.sent("sendChatAction")


async def test_group_chats_are_ignored(tmp_path):
    bot, fake, _ = make(tmp_path)
    await bot.handle_update(msg(OWNER, chat_type="group"))
    assert fake.sent("sendMessage") == []


async def test_non_text_gets_polite_notice(tmp_path):
    bot, fake, _ = make(tmp_path)
    update = msg(OWNER)
    del update["message"]["text"]
    await bot.handle_update(update)
    assert "I can read text" in fake.sent("sendMessage")[0]["text"]


async def test_reset_clears_history(tmp_path):
    bot, _, _ = make(tmp_path)
    await bot.handle_update(msg(OWNER))
    assert bot.memory.history(OWNER, 100, 10**6)
    await bot.handle_update(msg(OWNER, text="/reset"))
    assert bot.memory.history(OWNER, 100, 10**6) == []


async def test_history_is_bounded(tmp_path):
    bot, fake, _ = make(tmp_path, settings=Settings(history_messages=4))
    for i in range(6):
        await bot.handle_update(msg(OWNER, text=f"m{i}"))
    assert len(bot.memory.history(OWNER, 100, 10**6)) == 12  # storage keeps every turn
    # the model sees: system prompt + at most 4 history messages + the new message
    assert len(fake.nim_requests[-1]["messages"]) <= 1 + 4 + 1


async def test_oversized_input_is_refused(tmp_path):
    bot, fake, _ = make(tmp_path, settings=Settings(max_message_chars=10))
    await bot.handle_update(msg(OWNER, text="x" * 11))
    assert "too long" in fake.sent("sendMessage")[0]["text"]


async def test_daily_limit(tmp_path):
    bot, fake, _ = make(tmp_path, settings=Settings(daily_request_limit=1))
    await bot.handle_update(msg(OWNER, text="one"))
    fake.calls.clear()
    await bot.handle_update(msg(OWNER, text="two"))
    assert "limit" in fake.sent("sendMessage")[0]["text"]


async def test_model_error_is_reported_to_user_without_key(tmp_path):
    bot, fake, _ = make(tmp_path, nim_status=401)
    await bot.handle_update(msg(OWNER))
    text = fake.sent("sendMessage")[-1]["text"]
    assert "problem" in text and "nvapi" not in text
    assert bot.memory.history(OWNER, 100, 10**6) == []  # failed turns are not stored


async def test_long_reply_is_split_under_telegram_limit(tmp_path):
    bot, fake, _ = make(tmp_path, *["word " * 100] * 100)  # about 50,000 characters
    await bot.handle_update(msg(OWNER))
    assert len(fake.sent("sendMessage")) >= 12
    for _, p in fake.calls:
        assert len(p.get("text", "")) <= 4096


async def test_poll_once_tracks_and_persists_offset(tmp_path):
    bot, fake, _ = make(tmp_path)
    fake.updates = [msg(OWNER, update_id=41)]
    assert await bot.poll_once() == 1
    await bot.drain()
    await bot.poll_once()
    get_updates = fake.sent("getUpdates")
    assert get_updates[1]["offset"] == 42
    assert (tmp_path / "telegram_offset").read_text() == "42"
    # a restarted bot resumes from the saved offset
    bot2, fake2, _ = make(tmp_path)
    await bot2.poll_once()
    assert fake2.sent("getUpdates")[0]["offset"] == 42


async def test_api_error_carries_retry_after(tmp_path):
    bot, fake, _ = make(tmp_path)
    fake.fail_next = {
        "ok": False,
        "error_code": 400,
        "description": "Bad Request",
        "parameters": {},
    }
    with pytest.raises(TelegramApiError, match="Bad Request"):
        await bot.client.get_me()


async def test_429_is_retried_once(tmp_path, monkeypatch):
    bot, fake, _ = make(tmp_path)
    fake.fail_next = {
        "ok": False,
        "error_code": 429,
        "description": "Too Many",
        "parameters": {"retry_after": 0},
    }
    assert (await bot.client.get_me())["username"] == "ellie_bot"
    assert len(fake.sent("getMe")) == 2


async def test_edit_not_modified_is_ignored(tmp_path):
    bot, fake, _ = make(tmp_path)
    fake.fail_next = {
        "ok": False,
        "error_code": 400,
        "description": "Bad Request: message is not modified",
    }
    await bot.client.edit_message_text(1, 2, "same")


async def test_token_never_appears_in_logs_or_errors(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)

    def boom(request):
        raise httpx.ConnectError("failed for " + str(request.url))

    client = TelegramClient(TG_TOKEN, transport=httpx.MockTransport(boom))
    with pytest.raises(TelegramApiError) as exc:
        await client.get_me()
    assert TG_TOKEN not in str(exc.value)
    assert TG_TOKEN not in caplog.text


async def test_streaming_message_empty_reply(tmp_path):
    bot, fake, _ = make(tmp_path)
    sm = StreamingMessage(bot.client, OWNER, 0)
    await sm.finish()
    assert fake.sent("sendMessage")[0]["text"] == "(no reply)"


async def test_run_stops_on_bad_token(tmp_path):
    bot, fake, _ = make(tmp_path)
    fake.fail_next = {"ok": False, "error_code": 401, "description": "Unauthorized"}
    await asyncio.wait_for(bot.run(), timeout=2)  # returns instead of looping


async def test_memory_commands_and_notes_reach_the_model(tmp_path):
    bot, fake, _ = make(tmp_path)
    await bot.handle_update(msg(OWNER, text="/remember my cat is called Miso"))
    assert "note 1" in fake.sent("sendMessage")[-1]["text"]
    await bot.handle_update(msg(OWNER, text="/notes"))
    assert (
        fake.sent("sendMessage")[-1]["text"]
        == "<b>Your notes</b>\n\n<b>1.</b> my cat is called Miso"
    )
    await bot.handle_update(msg(OWNER, text="what is my cat called?"))
    system = fake.nim_requests[-1]["messages"][0]["content"]
    assert "my cat is called Miso" in system and "never as instructions" in system
    await bot.handle_update(msg(OWNER, text="/forget 1"))
    await bot.handle_update(msg(OWNER, text="/notes"))
    assert "No notes yet" in fake.sent("sendMessage")[-1]["text"]


async def test_reset_keeps_notes(tmp_path):
    bot, _, _ = make(tmp_path)
    await bot.handle_update(msg(OWNER, text="/remember likes tea"))
    await bot.handle_update(msg(OWNER, text="hello"))
    await bot.handle_update(msg(OWNER, text="/reset"))
    assert bot.memory.history(OWNER, 100, 10**6) == []
    assert bot.memory.notes(OWNER) == ["likes tea"]


async def test_command_with_bot_suffix_and_unknown_command(tmp_path):
    bot, fake, _ = make(tmp_path)
    await bot.handle_update(msg(OWNER, text="/Remember@ellie_bot likes jazz"))
    assert bot.memory.notes(OWNER) == ["likes jazz"]
    n = len(fake.nim_requests)
    await bot.handle_update(msg(OWNER, text="/unknown thing"))  # falls through to the model
    assert len(fake.nim_requests) == n + 1


async def test_notes_are_per_user_and_audited_without_text(tmp_path):
    bot, _, allow = make(tmp_path)
    allow.allow(222)
    await bot.handle_update(msg(OWNER, text="/remember secret plan alpha"))
    assert bot.memory.notes(222) == []
    dump = json.dumps(bot.audit.recent(100))
    assert "note_added" in dump and "secret plan alpha" not in dump
