import json

import httpx
import pytest

from openellie.nim import Message, NimClient, NimError


def sse(*deltas: str) -> bytes:
    lines = [
        "data: " + json.dumps({"choices": [{"delta": {"content": d}}]}) + "\n\n" for d in deltas
    ]
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def client(handler, **kw) -> NimClient:
    return NimClient(
        "nvapi-SECRETSECRET123",
        "https://example.test/v1",
        "m",
        transport=httpx.MockTransport(handler),
        **kw,
    )


async def collect(c: NimClient) -> str:
    return "".join([d async for d in c.stream_chat([Message("user", "hi")])])


async def test_streams_deltas():
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer nvapi-SECRETSECRET123"
        assert json.loads(req.content)["stream"] is True
        return httpx.Response(200, content=sse("Hel", "lo"))

    assert await collect(client(handler)) == "Hello"


async def test_ignores_reasoning_only_chunks():
    body = (
        b'data: {"choices":[{"delta":{"reasoning_content":"thinking"}}]}\n\n'
        b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
        b"data: [DONE]\n\n"
    )
    assert await collect(client(lambda r: httpx.Response(200, content=body))) == "ok"


async def test_retries_on_429_then_succeeds(monkeypatch):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "0"})
        return httpx.Response(200, content=sse("done"))

    assert await collect(client(handler)) == "done"
    assert calls["n"] == 2


async def test_gives_up_after_max_retries():
    c = client(lambda r: httpx.Response(503, headers={"retry-after": "0"}), max_retries=1)
    with pytest.raises(NimError) as exc:
        await collect(c)
    assert exc.value.status == 503


async def test_bad_key_is_not_retried_and_hides_key():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(401, text="bad nvapi-SECRETSECRET123")

    with pytest.raises(NimError) as exc:
        await collect(client(handler))
    assert calls["n"] == 1
    assert "SECRETSECRET" not in str(exc.value)


async def test_error_body_is_redacted():
    c = client(lambda r: httpx.Response(400, text="invalid nvapi-SECRETSECRET123 here"))
    with pytest.raises(NimError) as exc:
        await collect(c)
    assert "SECRETSECRET" not in str(exc.value)


async def test_list_models():
    body = {"data": [{"id": "a"}, {"id": "b"}]}
    c = client(lambda r: httpx.Response(200, json=body))
    assert await c.list_models() == ["a", "b"]


async def test_list_models_rejected_key():
    c = client(lambda r: httpx.Response(401))
    with pytest.raises(NimError, match="rejected"):
        await c.list_models()


async def test_thinking_is_off_by_default_and_can_be_enabled():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=sse("ok"))

    await collect(client(handler))
    assert seen[-1]["chat_template_kwargs"] == {"enable_thinking": False}

    await collect(client(handler, thinking=True))
    assert "chat_template_kwargs" not in seen[-1]


async def test_busy_error_includes_the_upstream_reason_without_the_key():
    body = {
        "error": {
            "message": "content safety screening is temporarily unavailable nvapi-SECRETSECRET123"
        }
    }
    c = client(
        lambda r: httpx.Response(503, json=body, headers={"retry-after": "0"}), max_retries=1
    )
    with pytest.raises(NimError) as exc:
        await collect(c)
    text = str(exc.value)
    assert "status 503" in text and "content safety screening" in text
    assert "SECRETSECRET" not in text


async def test_busy_error_without_a_body_still_works():
    c = client(lambda r: httpx.Response(503, headers={"retry-after": "0"}), max_retries=0)
    with pytest.raises(NimError, match=r"busy \(status 503\)$"):
        await collect(c)


async def test_retry_after_zero_means_retry_immediately(monkeypatch):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr("openellie.nim.asyncio.sleep", fake_sleep)
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return (
            httpx.Response(429, headers={"retry-after": "0"})
            if calls["n"] == 1
            else httpx.Response(200, content=sse("ok"))
        )

    assert await collect(client(handler)) == "ok"
    assert sleeps == [0.0]


async def test_per_call_max_retries_overrides_the_default():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503, headers={"retry-after": "0"})

    c = client(handler, max_retries=5)
    with pytest.raises(NimError):
        async for _ in c.stream_chat([Message("user", "hi")], max_retries=1):
            pass
    assert calls["n"] == 2  # first try plus one retry, not six


# ----- tool calls -----


def tool_chunk(index=0, id_=None, name=None, args=None):
    fragment = {"index": index, "function": {}}
    if id_:
        fragment["id"] = id_
    if name:
        fragment["function"]["name"] = name
    if args is not None:
        fragment["function"]["arguments"] = args
    return {"choices": [{"delta": {"tool_calls": [fragment]}}]}


def stream_of(*chunks):
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode())


async def turn_events(c, **kwargs):
    return [e async for e in c.stream_turn([Message("user", "hi")], **kwargs)]


async def test_a_whole_tool_call_in_one_chunk():
    from openellie.nim import ToolCall, ToolCalls

    c = client(lambda r: stream_of(tool_chunk(0, "call-1", "calculate", '{"expression": "1+1"}')))
    assert await turn_events(c) == [
        ToolCalls((ToolCall("call-1", "calculate", '{"expression": "1+1"}'),))
    ]


async def test_tool_call_arguments_arriving_in_fragments_are_joined():
    c = client(
        lambda r: stream_of(
            tool_chunk(0, "c1", "set_reminder", '{"text": "ca'),
            tool_chunk(0, None, None, 'll mum", "delay'),
            tool_chunk(0, None, None, '_minutes": 5}'),
        )
    )
    [event] = await turn_events(c)
    assert event.calls[0].name == "set_reminder"
    assert json.loads(event.calls[0].arguments) == {"text": "call mum", "delay_minutes": 5}


async def test_several_calls_stay_apart_by_index_and_the_name_is_taken_once():
    c = client(
        lambda r: stream_of(
            tool_chunk(0, "a", "get_current_time", "{}"),
            tool_chunk(1, "b", "calculate", '{"expression":'),
            tool_chunk(0, None, "get_current_time", None),  # a repeated name must not double up
            tool_chunk(1, None, None, '"2+2"}'),
        )
    )
    [event] = await turn_events(c)
    assert [(x.id, x.name) for x in event.calls] == [("a", "get_current_time"), ("b", "calculate")]
    assert json.loads(event.calls[1].arguments) == {"expression": "2+2"}


async def test_text_comes_first_then_the_tool_calls_and_empty_arguments_become_an_object():
    from openellie.nim import TextDelta, ToolCalls

    text_chunk = {"choices": [{"delta": {"content": "Checking"}}]}
    c = client(lambda r: stream_of(text_chunk, tool_chunk(0, "c", "get_current_time", None)))
    events = await turn_events(c)
    assert events[0] == TextDelta("Checking")
    assert isinstance(events[1], ToolCalls) and events[1].calls[0].arguments == "{}"


async def test_fragments_without_a_name_are_dropped():
    c = client(lambda r: stream_of(tool_chunk(0, "c", None, "{}")))
    assert await turn_events(c) == []


async def test_tools_are_sent_in_the_request_only_when_given():
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=sse("ok"))

    spec = [{"type": "function", "function": {"name": "t", "parameters": {"type": "object"}}}]
    await turn_events(client(handler), tools=spec)
    await turn_events(client(handler))
    assert seen[0]["tools"] == spec and seen[0]["tool_choice"] == "auto"
    assert "tools" not in seen[1] and "tool_choice" not in seen[1]


async def test_a_busy_model_is_retried_before_any_tool_call_is_seen():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, headers={"retry-after": "0"})
        return stream_of(tool_chunk(0, "c", "get_current_time", "{}"))

    [event] = await turn_events(client(handler, max_retries=1))
    assert event.calls[0].name == "get_current_time" and calls["n"] == 2


def test_messages_serialise_for_tool_use():
    call = [{"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]
    assert Message("assistant", None, tool_calls=call).to_dict() == {
        "role": "assistant",
        "content": None,
        "tool_calls": call,
    }
    assert Message("tool", "result", tool_call_id="c1").to_dict() == {
        "role": "tool",
        "content": "result",
        "tool_call_id": "c1",
    }
    assert Message("user", "hi").to_dict() == {"role": "user", "content": "hi"}
