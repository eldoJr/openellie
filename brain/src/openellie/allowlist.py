"""Who may talk to the assistant on Telegram.

Unknown senders get no reply at all. They are remembered in a small in-memory
"pending" list so the owner can approve them from the terminal. Approval never
happens from chat.
"""

from __future__ import annotations

import json
import os
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass
from pathlib import Path

MAX_PENDING = 20
MAX_NAME_CHARS = 64


@dataclass(frozen=True)
class Pending:
    user_id: int
    first_name: str
    username: str


def _clean(text: object) -> str:
    """Names come from strangers. Keep printable characters and cap the length."""
    text = text if isinstance(text, str) else ""
    return "".join(ch for ch in text if ch.isprintable())[:MAX_NAME_CHARS]


class Allowlist:
    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._allowed: set[int] = set()
        self._pending: OrderedDict[int, Pending] = OrderedDict()
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        data = json.loads(self._path.read_text())
        self._allowed = {int(x) for x in data.get("allowed", [])}

    def _save(self) -> None:
        tmp = self._path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"allowed": sorted(self._allowed)}, fh)
        os.replace(tmp, self._path)

    def is_allowed(self, user_id: int) -> bool:
        return user_id in self._allowed

    def allowed(self) -> list[int]:
        with self._lock:
            return sorted(self._allowed)

    def allow(self, user_id: int) -> None:
        with self._lock:
            self._allowed.add(user_id)
            self._pending.pop(user_id, None)
            self._save()

    def deny(self, user_id: int) -> bool:
        with self._lock:
            existed = user_id in self._allowed
            self._allowed.discard(user_id)
            self._pending.pop(user_id, None)
            if existed:
                self._save()
            return existed

    def note_pending(self, user_id: int, first_name: object, username: object) -> None:
        with self._lock:
            if user_id in self._allowed:
                return
            # Keep the FIRST people to write, not the latest: otherwise a flood of strangers
            # could push the owner off the list before they approve themselves.
            if user_id not in self._pending and len(self._pending) >= MAX_PENDING:
                return
            self._pending[user_id] = Pending(user_id, _clean(first_name), _clean(username))

    def pending(self) -> list[dict]:
        with self._lock:
            return [asdict(p) for p in self._pending.values()]
