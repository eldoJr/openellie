"""Reminders: stored in SQLite so they survive restarts, sent by the Telegram bot when due."""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

MAX_PENDING_PER_USER = 50
MAX_DELAY_MINUTES = 525_600  # one year
MAX_TEXT_CHARS = 300
SEND_ATTEMPTS = 5

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    due_ts REAL NOT NULL,
    text TEXT NOT NULL,
    created_ts REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders (status, due_ts);
"""


@dataclass(frozen=True)
class Reminder:
    id: int
    user_id: int
    chat_id: int
    due_ts: float
    text: str


class ReminderStore:
    def __init__(self, path: Path | None):
        """`path=None` keeps reminders in memory (used by tests)."""
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()
        if path:
            path.chmod(0o600)

    def add(self, user_id: int, chat_id: int, due_ts: float, text: str) -> int:
        with self._lock:
            pending = self._db.execute(
                "SELECT COUNT(*) FROM reminders WHERE user_id = ? AND status = 'pending'",
                (user_id,),
            ).fetchone()[0]
            if pending >= MAX_PENDING_PER_USER:
                raise ToolError(f"You already have {MAX_PENDING_PER_USER} pending reminders.")
            cur = self._db.execute(
                "INSERT INTO reminders (user_id, chat_id, due_ts, text, created_ts) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, chat_id, due_ts, text, time.time()),
            )
            self._db.commit()
            return int(cur.lastrowid)

    def due(self, now: float) -> list[Reminder]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, user_id, chat_id, due_ts, text FROM reminders "
                "WHERE status = 'pending' AND due_ts <= ? ORDER BY due_ts LIMIT 20",
                (now,),
            ).fetchall()
        return [Reminder(*row) for row in rows]

    def mark_sent(self, reminder_id: int) -> None:
        self._set_status(reminder_id, "sent")

    def record_failure(self, reminder_id: int) -> None:
        """Count a failed delivery. After several failures the reminder is given up."""
        with self._lock:
            self._db.execute(
                "UPDATE reminders SET attempts = attempts + 1, "
                "status = CASE WHEN attempts + 1 >= ? THEN 'failed' ELSE status END WHERE id = ?",
                (SEND_ATTEMPTS, reminder_id),
            )
            self._db.commit()

    def pending(self, user_id: int) -> list[Reminder]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, user_id, chat_id, due_ts, text FROM reminders "
                "WHERE user_id = ? AND status = 'pending' ORDER BY due_ts",
                (user_id,),
            ).fetchall()
        return [Reminder(*row) for row in rows]

    def cancel(self, user_id: int, reminder_id: int) -> bool:
        with self._lock:
            cur = self._db.execute(
                "UPDATE reminders SET status = 'cancelled' "
                "WHERE id = ? AND user_id = ? AND status = 'pending'",
                (reminder_id, user_id),
            )
            self._db.commit()
            return cur.rowcount > 0

    def _set_status(self, reminder_id: int, status: str) -> None:
        with self._lock:
            self._db.execute("UPDATE reminders SET status = ? WHERE id = ?", (status, reminder_id))
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _local(ts: float, ctx: ToolContext) -> str:
    return datetime.fromtimestamp(ts, ctx.now().tzinfo).strftime("%a %Y-%m-%d %H:%M")


async def _set_reminder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    delay, at = args.get("delay_minutes"), args.get("at")
    if (delay is None) == (at is None):
        raise ToolError("Give exactly one of delay_minutes or at.")
    now = ctx.now()
    if delay is not None:
        due = now + timedelta(minutes=delay)
    else:
        try:
            due = datetime.strptime(at.strip().replace("T", " "), "%Y-%m-%d %H:%M").replace(
                tzinfo=now.tzinfo
            )
        except ValueError:
            raise ToolError("Use the local time format YYYY-MM-DD HH:MM.") from None
        if due <= now:
            raise ToolError("That time has already passed.")
        if due - now > timedelta(minutes=MAX_DELAY_MINUTES):
            raise ToolError("Reminders can be at most a year ahead.")
    reminder_id = ctx.reminders.add(ctx.user_id, ctx.chat_id, due.timestamp(), args["text"].strip())
    return ToolResult(f"Reminder {reminder_id} set for {_local(due.timestamp(), ctx)}.")


SET_REMINDER = Tool(
    name="set_reminder",
    description=(
        "Send the user a reminder message later. Give EITHER delay_minutes (for 'in 20 minutes') "
        "OR at (a local date and time 'YYYY-MM-DD HH:MM', for 'tomorrow at 9'). "
        "Work out 'at' from the current local time given in your instructions."
    ),
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT_CHARS},
            "delay_minutes": {"type": "integer", "minimum": 1, "maximum": MAX_DELAY_MINUTES},
            "at": {"type": "string", "maxLength": 20},
        },
        "required": ["text"],
    },
    permission=Permission.WRITE,
    confirm=Confirm.WHEN_TAINTED,  # the user asked directly: no prompt, unless outside content is involved
    handler=_set_reminder,
    describe=lambda a: (
        f"Set a reminder: {a.get('text', '')} "
        f"({'in ' + str(a['delay_minutes']) + ' min' if 'delay_minutes' in a else 'at ' + str(a.get('at'))})"
    )[:300],
)


async def _list_reminders(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    items = ctx.reminders.pending(ctx.user_id)
    if not items:
        return ToolResult("No pending reminders.")
    return ToolResult("\n".join(f"{r.id}. {_local(r.due_ts, ctx)}: {r.text}" for r in items))


LIST_REMINDERS = Tool(
    name="list_reminders",
    description="List the user's pending reminders with their numbers.",
    parameters={"type": "object", "properties": {}},
    permission=Permission.READ,
    confirm=Confirm.NEVER,
    handler=_list_reminders,
    describe=lambda a: "List your reminders",
)


async def _cancel_reminder(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    if not ctx.reminders.cancel(ctx.user_id, args["id"]):
        raise ToolError(f"There is no pending reminder {args['id']}.")
    return ToolResult(f"Cancelled reminder {args['id']}.")


CANCEL_REMINDER = Tool(
    name="cancel_reminder",
    description="Cancel a pending reminder by its number (see list_reminders).",
    parameters={
        "type": "object",
        "properties": {"id": {"type": "integer", "minimum": 1}},
        "required": ["id"],
    },
    permission=Permission.WRITE,
    confirm=Confirm.WHEN_TAINTED,
    handler=_cancel_reminder,
    describe=lambda a: f"Cancel reminder {a.get('id')}",
)
