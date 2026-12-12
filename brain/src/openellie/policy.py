"""One place that decides whether a message may reach the model.

Checks, in order: approved sender, message size, per-minute rate, daily quota.
Everything the policy decides is written to the audit log.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from .allowlist import Allowlist
from .audit import AuditLog
from .config import Settings

log = logging.getLogger("openellie.policy")

IGNORED_LOG_INTERVAL_S = (
    600  # log repeat strangers at most this often, so spam cannot flood the log
)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str = "ok"
    reply: str | None = None  # what to tell the user; None means stay silent


class Policy:
    def __init__(
        self,
        settings: Settings,
        allowlist: Allowlist,
        audit: AuditLog,
        *,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], date] = date.today,
    ):
        self._settings = settings
        self._allowlist = allowlist
        self._audit = audit
        self._clock = clock
        self._today = today
        self._recent: dict[int, deque[float]] = defaultdict(deque)
        self._daily: dict[int, tuple[date, int]] = {}
        self._daily_heavy: dict[int, tuple[date, int]] = {}
        self._daily_tools: dict[int, tuple[date, int]] = {}
        self._ignored_logged: dict[int, float] = {}

    def is_approved(self, user_id: int) -> bool:
        """Is this sender approved? Strangers are logged (rate limited) and get no reply."""
        if self._allowlist.is_allowed(user_id):
            return True
        now = self._clock()
        last = self._ignored_logged.get(user_id)
        if last is None or now - last > IGNORED_LOG_INTERVAL_S:
            self._ignored_logged[user_id] = now
            self._audit.record("ignored_unapproved", user_id=user_id)
            # Same rate limit as the audit record, so a stranger cannot grow the log.
            log.info("ignored message from unapproved user %d", user_id)
        return False

    def admit(self, user_id: int, text: str, *, heavy: bool = False) -> Decision:
        """Decide whether an approved user's message may be sent to the model.

        Requests for the heavy model (photos, files, /deep) also have their own daily cap.
        """
        s = self._settings
        if len(text) > s.max_message_chars:
            return self._deny(
                user_id, "too_long", "That message is too long for me. Please shorten it."
            )

        now = self._clock()
        window = self._recent[user_id]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= s.rate_limit_per_minute:
            return self._deny(
                user_id,
                "rate_limited",
                "One moment, Sir. That is more requests than I can take this minute.",
            )

        day, count = self._daily.get(user_id, (self._today(), 0))
        if day != self._today():
            count = 0
        if count >= s.daily_request_limit:
            return self._deny(
                user_id, "daily_limit", "Daily request limit reached. Try again tomorrow."
            )

        h_day, h_count = self._daily_heavy.get(user_id, (self._today(), 0))
        if h_day != self._today():
            h_count = 0
        if heavy and h_count >= s.daily_heavy_limit:
            return self._deny(
                user_id,
                "daily_heavy_limit",
                "Daily limit for photos, files and /deep reached. Normal chat still works.",
            )

        window.append(now)
        self._daily[user_id] = (self._today(), count + 1)
        if heavy:
            self._daily_heavy[user_id] = (self._today(), h_count + 1)
        return Decision(True)

    def admit_tool(self, user_id: int) -> bool:
        """Count one tool call against the daily cap. False means the cap is reached."""
        day, count = self._daily_tools.get(user_id, (self._today(), 0))
        if day != self._today():
            count = 0
        if count >= self._settings.daily_tool_limit:
            return False
        self._daily_tools[user_id] = (self._today(), count + 1)
        return True

    def _deny(self, user_id: int, reason: str, reply: str) -> Decision:
        self._audit.record("denied", user_id=user_id, reason=reason)
        return Decision(False, reason, reply)
