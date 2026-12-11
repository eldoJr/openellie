"""Chooses which NVIDIA model answers, and falls back when one is failing.

Routing:
- messages with an image go to the heavy model, the only one that can see images
- `/deep` questions prefer the heavy model
- everything else goes to the fast model

Fallback happens only BEFORE the first token reaches the user. Once text is on screen, a
failure is reported as-is, because switching models mid-reply would mix two answers.

A small circuit breaker stops sending requests to a model that keeps failing, so each new
message does not pay the retry delay again. After a cool-down it is tried again.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from .audit import AuditLog
from .config import Settings
from .nim import Message, NimClient, NimError

log = logging.getLogger("openellie.router")

# Errors that retrying elsewhere cannot fix. A bad key or a malformed request would fail
# on the other model too, and hiding that would make bugs hard to see.
PERMANENT_STATUSES = {400, 401, 403, 404, 413, 422}


@dataclass(frozen=True)
class Candidate:
    model: str
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Breaker:
    failures: int = 0
    open_until: float = 0.0


class ModelRouter:
    def __init__(
        self,
        nim: NimClient,
        settings: Settings,
        audit: AuditLog | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._nim = nim
        self._s = settings
        self._audit = audit
        self._clock = clock
        self._breakers: dict[str, _Breaker] = {}

    # ----- planning -----

    def _fast(self) -> Candidate:
        # No options: the client's default turns thinking off for fast chat.
        return Candidate(self._s.model)

    def _heavy(self, *, vision: bool, effort: str | None = None) -> Candidate:
        return Candidate(
            self._s.heavy_model,
            {
                "temperature": 0.6 if vision else 0.7,
                "reasoning": {"reasoning_effort": effort or self._s.heavy_reasoning_effort},
            },
        )

    def plan(self, *, vision: bool = False, prefer_heavy: bool = False) -> list[Candidate]:
        if vision:
            candidates = [self._heavy(vision=True)]  # only the heavy model accepts images
        elif prefer_heavy:
            candidates = [self._heavy(vision=False), self._fast()]
        else:
            # As a fallback the heavy model skips reasoning, so the user is not kept waiting.
            candidates = [self._fast(), self._heavy(vision=False, effort="none")]
        if not self._s.fallback_enabled:
            candidates = candidates[:1]
        ready = [c for c in candidates if not self._is_open(c.model)]
        # If every model is cooling down, try them anyway rather than refuse to answer.
        return ready or candidates

    def reply(
        self, messages: list[Message], *, vision: bool = False, prefer_heavy: bool = False
    ) -> RoutedReply:
        """Text-only streaming with fallback."""

        def open_stream(cand: Candidate, max_retries: int | None):
            return self._nim.stream_chat(
                messages, model=cand.model, max_retries=max_retries, **cand.options
            )

        return RoutedReply(self, self.plan(vision=vision, prefer_heavy=prefer_heavy), open_stream)

    def turn(
        self,
        messages: list[Message],
        *,
        tools: list[dict] | None = None,
        vision: bool = False,
        prefer_heavy: bool = False,
    ) -> RoutedReply:
        """One model turn that may end in tool calls. Events are TextDelta and ToolCalls."""

        def open_stream(cand: Candidate, max_retries: int | None):
            return self._nim.stream_turn(
                messages, tools=tools, model=cand.model, max_retries=max_retries, **cand.options
            )

        return RoutedReply(self, self.plan(vision=vision, prefer_heavy=prefer_heavy), open_stream)

    # ----- circuit breaker -----

    def _is_open(self, model: str) -> bool:
        b = self._breakers.get(model)
        return b is not None and self._clock() < b.open_until

    def record_success(self, model: str) -> None:
        self._breakers.pop(model, None)

    def record_failure(self, model: str, exc: NimError) -> None:
        b = self._breakers.setdefault(model, _Breaker())
        b.failures += 1
        if b.failures >= self._s.breaker_failures:
            b.open_until = self._clock() + self._s.breaker_cooldown_s
            b.failures = 0
            log.warning(
                "model %s paused for %.0fs after repeated failures",
                model,
                self._s.breaker_cooldown_s,
            )
            if self._audit:
                self._audit.record(
                    "breaker_open",
                    model=model,
                    status=exc.status,
                    cooldown_s=self._s.breaker_cooldown_s,
                )

    @staticmethod
    def can_fall_back(exc: NimError) -> bool:
        return exc.status is None or exc.status not in PERMANENT_STATUSES

    def note_fallback(self, source: str, target: str, exc: NimError) -> None:
        log.warning("falling back from %s to %s (status %s)", source, target, exc.status)
        if self._audit:
            self._audit.record("model_fallback", source=source, target=target, status=exc.status)


class RoutedReply:
    """Async iterable of stream items. After iteration starts, `model` names who answered.

    Items are text strings for `reply()` and TextDelta or ToolCalls events for `turn()`.
    """

    def __init__(
        self,
        router: ModelRouter,
        candidates: list[Candidate],
        open_stream: Callable[[Candidate, int | None], AsyncIterator[Any]],
    ):
        self._router = router
        self._candidates = candidates
        self._open_stream = open_stream
        self.model: str | None = None
        self.fell_back_from: str | None = None

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._run()

    async def _run(self) -> AsyncIterator[Any]:
        router = self._router
        for index, cand in enumerate(self._candidates):
            is_last = index == len(self._candidates) - 1
            started = False
            try:
                # With a fallback ahead, give up on this model quickly.
                async for item in self._open_stream(cand, None if is_last else 1):
                    if not started:
                        started = True
                        self.model = cand.model
                        router.record_success(cand.model)
                    yield item
                if started:
                    return
                # The stream ended without any answer (for example, reasoning used the
                # whole token budget). That is a failure, not an empty answer.
                raise NimError("the model returned no answer text", None)
            except NimError as exc:
                if started:
                    raise  # output is already on screen: report the failure, do not switch
                router.record_failure(cand.model, exc)
                if is_last or not router.can_fall_back(exc):
                    raise
                if self.fell_back_from is None:
                    self.fell_back_from = cand.model
                router.note_fallback(cand.model, self._candidates[index + 1].model, exc)
