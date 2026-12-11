"""Async client for NVIDIA NIM's OpenAI-compatible API, with streaming."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx

from .secrets import redact

log = logging.getLogger("openellie.nim")

RETRY_STATUSES = {429, 500, 502, 503, 504}


class NimError(Exception):
    """Raised for model API failures. Messages never contain the API key."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass
class Message:
    role: str  # "system" | "user" | "assistant" | "tool"
    content: str | list[dict[str, Any]] | None  # a list holds OpenAI-style multimodal parts
    tool_calls: list[dict[str, Any]] | None = None  # set on an assistant turn that calls tools
    tool_call_id: str | None = None  # set on a tool result

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            data["tool_calls"] = self.tool_calls
        if self.tool_call_id:
            data["tool_call_id"] = self.tool_call_id
        return data


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text exactly as the model wrote it. Validate before use.


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCalls:
    calls: tuple[ToolCall, ...]


StreamEvent = TextDelta | ToolCalls


class NimClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        *,
        timeout_s: float = 60.0,
        max_retries: int = 2,
        thinking: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._api_key = api_key
        self._model = model
        self._thinking = thinking
        self._max_retries = max_retries
        # One long-lived client: connection pooling avoids setup cost per message.
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=httpx.Timeout(timeout_s, connect=10.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    def _err(self, text: str) -> str:
        return redact(text, self._api_key)[:300]

    async def list_models(self) -> list[str]:
        try:
            resp = await self._http.get("/models")
        except httpx.HTTPError as exc:
            raise NimError(f"Could not reach NVIDIA: {type(exc).__name__}") from None
        if resp.status_code in (401, 403):
            raise NimError("NVIDIA rejected the API key", resp.status_code)
        if resp.status_code != 200:
            raise NimError(f"Model list failed with status {resp.status_code}", resp.status_code)
        return [m["id"] for m in resp.json().get("data", [])]

    async def stream_chat(
        self,
        messages: list[Message],
        *,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        reasoning: dict[str, Any] | None = None,
        max_retries: int | None = None,
    ) -> AsyncIterator[str]:
        """Text-only streaming. See stream_turn for the full version with tools."""
        async for event in self.stream_turn(
            messages,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning=reasoning,
            max_retries=max_retries,
        ):
            if isinstance(event, TextDelta):
                yield event.text

    async def stream_turn(
        self,
        messages: list[Message],
        *,
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 1024,
        reasoning: dict[str, Any] | None = None,
        max_retries: int | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Yield TextDelta events, then one ToolCalls event if the model wants tools.

        Retries (with backoff) only before the first event.

        `reasoning` replaces the default "thinking off" setting. The heavy model takes
        `{"reasoning_effort": "low"}` instead of chat_template_kwargs.
        `max_retries` overrides the client default. The router lowers it when another
        model is available, so a failing model does not delay the fallback.
        """
        payload: dict[str, Any] = {
            "model": model or self._model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if reasoning is not None:
            payload.update(reasoning)
        elif not self._thinking:
            # Nemotron reasons before answering by default. For chat, that delayed the
            # first answer token from ~0.3s to ~2.8s in our benchmark (scripts/bench_ttft.py).
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        started = time.monotonic()
        limit = self._max_retries if max_retries is None else max_retries
        attempt = 0
        while True:
            try:
                async for event in self._stream_once(payload, started):
                    yield event
                return
            except _Retryable as exc:
                attempt += 1
                if attempt > limit:
                    raise NimError(str(exc), exc.status) from None
                delay = (
                    exc.retry_after if exc.retry_after is not None else min(2 ** (attempt - 1), 8)
                )
                log.warning("NIM busy (status %s), retry %d in %.1fs", exc.status, attempt, delay)
                await asyncio.sleep(delay)

    async def _stream_once(self, payload: dict, started: float) -> AsyncIterator[StreamEvent]:
        yielded = False  # once True, the caller has seen output, so we can no longer retry
        logged_first = False
        pending: dict[int, dict[str, str]] = {}  # tool calls arrive in fragments, by index
        try:
            async with self._http.stream("POST", "/chat/completions", json=payload) as resp:
                if resp.status_code in (401, 403):
                    raise NimError("NVIDIA rejected the API key", resp.status_code)
                if resp.status_code in RETRY_STATUSES:
                    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                    reason = _upstream_reason(await resp.aread())
                    detail = f": {self._err(reason)}" if reason else ""
                    raise _Retryable(
                        f"NVIDIA is busy (status {resp.status_code}){detail}",
                        resp.status_code,
                        retry_after,
                    )
                if resp.status_code != 200:
                    body = (await resp.aread()).decode("utf-8", "replace")
                    raise NimError(
                        f"Model request failed ({resp.status_code}): {self._err(body)}",
                        resp.status_code,
                    )
                async for line in resp.aiter_lines():
                    delta = _parse_delta(line)
                    if delta is _DONE:
                        break
                    if not delta:
                        continue
                    # Reasoning tokens (reasoning_content) are ignored: only final text.
                    text = delta.get("content")
                    fragments = delta.get("tool_calls") or []
                    if (text or fragments) and not logged_first:
                        log.info("time_to_first_token=%.3fs", time.monotonic() - started)
                        logged_first = True
                    for fragment in fragments:
                        entry = pending.setdefault(
                            fragment.get("index", 0), {"id": "", "name": "", "args": ""}
                        )
                        entry["id"] = fragment.get("id") or entry["id"]
                        function = fragment.get("function") or {}
                        if function.get("name") and not entry["name"]:
                            entry["name"] = function["name"]  # the name is sent once
                        entry["args"] += function.get("arguments") or ""
                    if text:
                        yielded = True
                        yield TextDelta(text)
        except httpx.TimeoutException:
            if not yielded:
                raise _Retryable("NVIDIA timed out", None, None) from None
            raise NimError("NVIDIA timed out mid-reply") from None
        except httpx.HTTPError as exc:
            if not yielded:
                raise _Retryable(f"Network error: {type(exc).__name__}", None, None) from None
            raise NimError(f"Connection lost mid-reply: {type(exc).__name__}") from None
        if pending:
            calls = tuple(
                ToolCall(e["id"] or f"call-{i}", e["name"], e["args"] or "{}")
                for i, e in sorted(pending.items())
                if e["name"]
            )
            if calls:
                yield ToolCalls(calls)
        log.info("turn_total=%.3fs", time.monotonic() - started)


class _Retryable(Exception):
    def __init__(self, message: str, status: int | None, retry_after: float | None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


_DONE = object()


def _upstream_reason(body: bytes) -> str:
    """Short human-readable reason from an NVIDIA error body, or an empty string."""
    try:
        data = json.loads(body)
    except ValueError:
        return ""
    error = data.get("error") if isinstance(data, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message.strip()[:120] if isinstance(message, str) else ""


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return min(float(value), 30.0)
    except ValueError:
        return None


def _parse_delta(line: str):
    """Return the delta dict from one SSE line, _DONE, or None for lines to skip."""
    if not line.startswith("data:"):
        return None
    data = line[5:].strip()
    if data == "[DONE]":
        return _DONE
    try:
        chunk = json.loads(data)
    except json.JSONDecodeError:
        return None
    choices = chunk.get("choices") or []
    if not choices:
        return None
    return choices[0].get("delta") or None
