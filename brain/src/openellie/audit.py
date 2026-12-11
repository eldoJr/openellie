"""Append-only audit log in SQLite.

Records what happened (who, what kind of event, sizes, outcomes), never what was said.
Message text, model replies and secrets are not stored. String values are redacted and
truncated as a second line of defence.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

from .secrets import redact

MAX_VALUE_CHARS = 200
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL
)
"""


class AuditLog:
    def __init__(self, path: Path | None):
        """`path=None` keeps the log in memory (used by tests)."""
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path) if path else ":memory:", check_same_thread=False)
        self._db.execute(SCHEMA)
        self._db.commit()
        if path:
            path.chmod(0o600)

    def record(self, kind: str, **fields: float | bool | str | None) -> None:
        clean = {}
        for key, value in fields.items():
            if isinstance(value, str):
                value = redact(value)[:MAX_VALUE_CHARS]
            clean[key] = value
        with self._lock:
            self._db.execute(
                "INSERT INTO events (ts, kind, detail) VALUES (?, ?, ?)",
                (time.time(), kind, json.dumps(clean, sort_keys=True)),
            )
            self._db.commit()

    def recent(self, limit: int = 50) -> list[dict]:
        limit = max(1, min(limit, 500))
        with self._lock:
            rows = self._db.execute(
                "SELECT id, ts, kind, detail FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [{"id": r[0], "ts": r[1], "kind": r[2], "detail": json.loads(r[3])} for r in rows]

    def prune(self, retention_days: int) -> int:
        cutoff = time.time() - retention_days * 86400
        with self._lock:
            cur = self._db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
            self._db.commit()
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            self._db.close()
