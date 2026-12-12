"""Pending approvals for actions requested from the web UI (and later the phone app).

The action itself is stored here, on the server, when the question is asked. A client
answers with the random id only, so an answer can approve or cancel the stored action but
never change it. Unanswered requests expire, and expiry means no.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from .agent import ConfirmRequest

Outcome = Literal["approved", "cancelled", "expired"]
Decision = Literal["ok", "unknown"]


@dataclass
class PendingApproval:
    id: str
    request: ConfirmRequest
    created: float
    expires: float
    stream: str  # the chat stream that asked, so a closed stream can withdraw its requests
    future: asyncio.Future = field(repr=False)

    def public(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        return {
            "id": self.id,
            "tool": self.request.tool,
            "description": self.request.description,
            "detail": self.request.detail,
            "tainted": self.request.tainted,
            "sources": list(self.request.sources),
            "warnings": list(self.request.warnings),
            "created": self.created,
            "expires_in": max(0, round(self.expires - now)),
        }


class ApprovalCenter:
    def __init__(self, timeout_s: float, clock: Callable[[], float] = time.time):
        self._timeout_s = timeout_s
        self._clock = clock
        self._pending: dict[str, PendingApproval] = {}

    async def ask(
        self,
        request: ConfirmRequest,
        stream: str,
        announce: Callable[[PendingApproval], Awaitable[None]],
    ) -> tuple[bool, Outcome, str]:
        """Store the request, announce it, and wait for an answer or the timeout."""
        now = self._clock()
        entry = PendingApproval(
            id=secrets.token_urlsafe(16),
            request=request,
            created=now,
            expires=now + self._timeout_s,
            stream=stream,
            future=asyncio.get_running_loop().create_future(),
        )
        self._pending[entry.id] = entry
        try:
            await announce(entry)
            approved = await asyncio.wait_for(entry.future, self._timeout_s)
            return approved, ("approved" if approved else "cancelled"), entry.id
        except TimeoutError:
            return False, "expired", entry.id
        finally:
            self._pending.pop(entry.id, None)

    def pending(self) -> list[dict]:
        now = self._clock()
        return [e.public(now) for e in self._pending.values() if not e.future.done()]

    def decide(self, approval_id: str, approve: bool) -> Decision:
        entry = self._pending.get(approval_id)
        if entry is None or entry.future.done():
            return "unknown"
        entry.future.set_result(approve)
        return "ok"

    def withdraw(self, stream: str) -> int:
        """Answer no to everything a stream asked, for example when its tab closed."""
        count = 0
        for entry in list(self._pending.values()):
            if entry.stream == stream and not entry.future.done():
                entry.future.set_result(False)
                count += 1
        return count
