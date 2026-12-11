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
