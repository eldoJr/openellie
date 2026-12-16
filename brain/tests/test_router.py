import json

import httpx
import pytest

from openellie.allowlist import Allowlist
from openellie.audit import AuditLog
from openellie.config import Settings
from openellie.nim import Message, NimClient, NimError
from openellie.router import ModelRouter
from openellie.telegram import FALLBACK_NOTICE, TelegramBot, TelegramClient

from .test_attachments import JPEG, photo_update
from .test_telegram import OWNER, TG_TOKEN, FakeTelegram, msg

FAST = Settings().model
HEAVY = Settings().heavy_model


class FakeNim:
    """Scripted stand-in for NimClient. `script[model]` is a list of behaviours, used in order."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[dict] = []

    async def stream_chat(self, messages, *, model=None, max_retries=None, **options):
        self.calls.append({"model": model, "max_retries": max_retries, **options})
        queue = self.script.get(model, [])
        behaviour = queue.pop(0) if len(queue) > 1 else (queue[0] if queue else "ok")
        if isinstance(behaviour, NimError):
            raise behaviour
        if behaviour == "empty":
            return
        if behaviour == "mid-error":
            yield "partial "
            raise NimError("connection lost", None)
        yield f"answer from {model.split('/')[-1]}"


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def router(script, clock=None, **settings):
    nim = FakeNim(script)
    audit = AuditLog(None)
    r = ModelRouter(nim, Settings(**settings), audit, clock=clock or Clock())
    return r, nim, audit


async def run(reply):
    return "".join([d async for d in reply])


def busy(status=503):
    return NimError(f"NVIDIA is busy (status {status})", status)


MESSAGES = [Message("user", "hi")]


# ----- planning -----


def test_default_plan_is_fast_then_heavy_without_reasoning():
    r, _, _ = router({})
    plan = r.plan()
    assert [c.model for c in plan] == [FAST, HEAVY]
    assert plan[0].options == {}  # client default: thinking off
    assert plan[1].options["reasoning"] == {"reasoning_effort": "none"}


def test_vision_plan_is_heavy_only():
    r, _, _ = router({})
    plan = r.plan(vision=True)
    assert [c.model for c in plan] == [HEAVY]
    assert plan[0].options["temperature"] == 0.6
    assert plan[0].options["reasoning"] == {"reasoning_effort": "low"}


def test_deep_plan_prefers_heavy_then_fast():
    r, _, _ = router({})
    assert [c.model for c in r.plan(prefer_heavy=True)] == [HEAVY, FAST]


def test_fallback_can_be_disabled():
    r, _, _ = router({}, fallback_enabled=False)
    assert [c.model for c in r.plan()] == [FAST]


# ----- behaviour -----


async def test_healthy_fast_model_answers_without_touching_heavy():
    r, nim, _ = router({})
    reply = r.reply(MESSAGES)
    assert await run(reply) == "answer from nemotron-3.5-lightning-30b-a3b"
    assert reply.model == FAST and reply.fell_back_from is None
    assert [c["model"] for c in nim.calls] == [FAST]


async def test_falls_back_to_heavy_when_fast_is_busy():
    r, nim, audit = router({FAST: [busy()]})
    reply = r.reply(MESSAGES)
    assert "nemotron-3.5-super" in await run(reply)
    assert reply.model == HEAVY and reply.fell_back_from == FAST
    assert nim.calls[0]["max_retries"] == 1  # do not wait long on a model that has a backup
    assert nim.calls[1]["max_retries"] is None  # last candidate gets the full retry budget
    event = next(e for e in audit.recent() if e["kind"] == "model_fallback")
    assert event["detail"] == {"source": FAST, "target": HEAVY, "status": 503}


async def test_network_errors_also_fall_back():
    r, _, _ = router({FAST: [NimError("Network error: ConnectError", None)]})
    reply = r.reply(MESSAGES)
    await run(reply)
    assert reply.model == HEAVY


async def test_empty_answer_counts_as_failure():
    r, _, _ = router({FAST: ["empty"]})
    reply = r.reply(MESSAGES)
    await run(reply)
    assert reply.model == HEAVY


@pytest.mark.parametrize("status", [400, 401, 403, 404, 413, 422])
async def test_permanent_errors_do_not_fall_back(status):
    r, nim, _ = router({FAST: [NimError("nope", status)]})
    with pytest.raises(NimError):
        await run(r.reply(MESSAGES))
    assert [c["model"] for c in nim.calls] == [FAST]


async def test_failure_after_text_started_is_not_retried_elsewhere():
    r, nim, _ = router({FAST: ["mid-error"]})
    got = []
    with pytest.raises(NimError, match="connection lost"):
        async for d in r.reply(MESSAGES):
            got.append(d)
    assert got == ["partial "]
    assert [c["model"] for c in nim.calls] == [FAST]


async def test_all_models_failing_raises_the_last_error():
    r, nim, _ = router({FAST: [busy(503)], HEAVY: [busy(429)]})
    with pytest.raises(NimError) as exc:
        await run(r.reply(MESSAGES))
    assert exc.value.status == 429
    assert len(nim.calls) == 2


async def test_vision_never_falls_back_to_the_text_only_model():
    r, nim, _ = router({HEAVY: [busy()]})
    with pytest.raises(NimError):
        await run(r.reply(MESSAGES, vision=True))
    assert [c["model"] for c in nim.calls] == [HEAVY]


# ----- circuit breaker -----


async def test_breaker_skips_a_failing_model_then_recovers():
    clock = Clock()
    r, nim, audit = router({FAST: [busy()]}, clock=clock, breaker_failures=2, breaker_cooldown_s=60)
    await run(r.reply(MESSAGES))  # failure 1, answered by heavy
    await run(r.reply(MESSAGES))  # failure 2, opens the breaker
    assert any(e["kind"] == "breaker_open" for e in audit.recent())

    nim.calls.clear()
    await run(r.reply(MESSAGES))  # fast is paused: go straight to heavy
    assert [c["model"] for c in nim.calls] == [HEAVY]

    clock.t += 61  # cool-down over: fast is tried again (and still fails in this script)
    nim.calls.clear()
    await run(r.reply(MESSAGES))
    assert [c["model"] for c in nim.calls] == [FAST, HEAVY]


async def test_success_resets_the_failure_count():
    r, _, _ = router({FAST: [busy(), "ok", busy(), "ok"]}, breaker_failures=2)
    for _ in range(4):
        await run(r.reply(MESSAGES))
    assert not r._is_open(FAST)  # failures were never consecutive


def test_when_everything_is_paused_the_router_still_tries():
    clock = Clock()
    r, _, _ = router({}, clock=clock, breaker_failures=1, breaker_cooldown_s=60)
    r.record_failure(FAST, busy())
    r.record_failure(HEAVY, busy())
    assert [c.model for c in r.plan()] == [FAST, HEAVY]


# ----- through the Telegram bot -----


def bot_with(tmp_path, behaviour):
    """Telegram bot whose NVIDIA mock answers per model: behaviour[model] = HTTP status."""
    fake = FakeTelegram()
    calls: list[str] = []

    def nim_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body["model"])
        status = behaviour.get(body["model"], 200)
        if status != 200:
            return httpx.Response(status, headers={"retry-after": "0"})
        text = "from " + body["model"].split("/")[-1][:20]
        chunk = {"choices": [{"delta": {"content": text}}]}
        return httpx.Response(
            200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
        )

    nim = NimClient(
        "nvapi-KEYKEYKEYKEY",
        "https://example.test/v1",
        "m",
        max_retries=0,
        transport=httpx.MockTransport(nim_handler),
    )
    allow = Allowlist(tmp_path / "a.json")
    allow.allow(OWNER)
    bot = TelegramBot(
        TelegramClient(TG_TOKEN, transport=httpx.MockTransport(fake.handler)),
        nim,
        allow,
        Settings(),
        tmp_path,
        poll_timeout=0,
        edit_interval_s=0,
    )
    return bot, fake, calls


def last_text(fake):
    edits = fake.sent("editMessageText")
    return (edits or fake.sent("sendMessage"))[-1]["text"]


async def test_deep_uses_the_heavy_model(tmp_path):
    bot, fake, calls = bot_with(tmp_path, {})
    await bot.handle_update(msg(OWNER, text="/deep explain monads"))
    assert calls == [HEAVY]
    assert last_text(fake).startswith("from nemotron-3.5-su")


async def test_deep_needs_a_question(tmp_path):
    bot, fake, calls = bot_with(tmp_path, {})
    await bot.handle_update(msg(OWNER, text="/deep"))
    assert "Use /deep" in fake.sent("sendMessage")[-1]["text"] and calls == []


async def test_deep_falls_back_to_fast_and_says_so(tmp_path):
    bot, fake, calls = bot_with(tmp_path, {HEAVY: 503})
    await bot.handle_update(msg(OWNER, text="/deep hard question"))
    assert calls == [HEAVY, HEAVY, FAST]  # one quick retry, then the fallback
    text = last_text(fake)
    assert text.startswith("<i>The big model is busy") and "from nemotron-3.5-li" in text
    stored = bot.memory.history(OWNER, 10, 10_000)
    assert stored[0].content == "hard question"  # the /deep prefix is not stored
    assert FALLBACK_NOTICE not in stored[1].content  # the notice is not stored as an answer


async def test_normal_chat_falls_back_quietly(tmp_path):
    bot, fake, calls = bot_with(tmp_path, {FAST: 503})
    await bot.handle_update(msg(OWNER, text="hello"))
    assert calls == [FAST, FAST, HEAVY]
    assert FALLBACK_NOTICE not in last_text(fake)
    assert "from nemotron-3.5-su" in last_text(fake)
    assert "model_fallback" in [e["kind"] for e in bot.audit.recent()]


async def test_photo_with_heavy_down_tells_the_user_and_does_not_use_fast(tmp_path):
    bot, fake, calls = bot_with(tmp_path, {HEAVY: 503})
    fake.files["photos/a.jpg"] = JPEG
    await bot.handle_update(photo_update())
    assert calls == [HEAVY]
    assert "problem" in fake.sent("sendMessage")[-1]["text"]


async def test_deep_counts_toward_the_heavy_daily_cap(tmp_path):
    bot, fake, calls = bot_with(tmp_path, {})
    bot._settings = Settings(daily_heavy_limit=1)
    bot._policy._settings = bot._settings
    await bot.handle_update(msg(OWNER, text="/deep one"))
    await bot.handle_update(msg(OWNER, text="/deep two"))
    assert "Daily limit for photos, files and /deep" in fake.sent("sendMessage")[-1]["text"]
    await bot.handle_update(msg(OWNER, text="normal chat still works"))
    assert calls[-1] == FAST


# ----- tool-aware turns -----


class TurnNim(FakeNim):
    """FakeNim that also supports stream_turn, yielding events."""

    async def stream_turn(self, messages, *, tools=None, model=None, max_retries=None, **options):
        from openellie.nim import TextDelta, ToolCall, ToolCalls

        self.calls.append({"model": model, "max_retries": max_retries, "tools": tools, **options})
        queue = self.script.get(model, [])
        behaviour = queue.pop(0) if len(queue) > 1 else (queue[0] if queue else "ok")
        if isinstance(behaviour, NimError):
            raise behaviour
        if behaviour == "tool":
            yield ToolCalls((ToolCall("c1", "get_current_time", "{}"),))
        elif behaviour != "empty":
            yield TextDelta("answer")


async def test_turn_passes_tools_and_falls_back_like_reply():
    from openellie.nim import TextDelta, ToolCalls

    nim = TurnNim({FAST: [busy()], HEAVY: ["tool"]})
    r = ModelRouter(nim, Settings(), AuditLog(None), clock=Clock())
    turn = r.turn(MESSAGES, tools=[{"type": "function"}])
    events = [e async for e in turn]
    assert isinstance(events[0], ToolCalls) and turn.model == HEAVY and turn.fell_back_from == FAST
    assert all(c["tools"] == [{"type": "function"}] for c in nim.calls)
    assert [c["model"] for c in nim.calls] == [FAST, HEAVY]
    assert TextDelta("x").text == "x"


async def test_turn_with_no_output_counts_as_a_failure():
    nim = TurnNim({FAST: ["empty"]})
    r = ModelRouter(nim, Settings(), AuditLog(None), clock=Clock())
    turn = r.turn(MESSAGES)
    [e async for e in turn]
    assert turn.model == HEAVY
