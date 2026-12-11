"""Paired phones: one-time pairing codes and per-device tokens.

A phone gets its own token, so it can be revoked alone and never needs the brain's main
API token. Only a SHA-256 hash of each device token is stored. Pairing codes live in
memory only, are single use, expire after a few minutes, and are thrown away after a few
wrong guesses.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

PAIRING_TTL_S = 300
MAX_PAIRING_FAILURES = 5
MAX_DEVICES = 10
LAST_SEEN_WRITE_S = 300  # write last-seen times at most this often
NAME_MAX = 40
_NAME_UNSAFE = re.compile(r"[^\w .,'()\-]", re.UNICODE)


class PairingError(Exception):
    """The message is safe to show to the person pairing."""


@dataclass
class Device:
    id: str
    name: str
    token_hash: str
    created: float
    last_seen: float

    def public(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "created": self.created,
            "last_seen": self.last_seen,
        }


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def clean_name(name: str) -> str:
    """A short display name. It comes from the phone, so keep it plain."""
    text = _NAME_UNSAFE.sub("", " ".join(name.split()))[:NAME_MAX].strip()
    return text or "iPhone"


class DeviceStore:
    def __init__(self, path: Path | None, clock: Callable[[], float] = time.time):
        """`path=None` keeps devices in memory (tests)."""
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._devices: dict[str, Device] = {}
        self._code: str | None = None
        self._code_expires = 0.0
        self._code_failures = 0
        self._dirty_since: float | None = None
        self._load()

    # ----- pairing -----

    def start_pairing(self) -> tuple[str, int]:
        """A new one-time code (replacing any earlier one) and its lifetime in seconds."""
        with self._lock:
            self._code = secrets.token_urlsafe(18)
            self._code_expires = self._clock() + PAIRING_TTL_S
            self._code_failures = 0
            return self._code, PAIRING_TTL_S

    def complete_pairing(self, code: str, name: str) -> tuple[Device, str]:
        """Exchange the code for a device and its token. The token is returned only here."""
        with self._lock:
            now = self._clock()
            if self._code is None or now > self._code_expires:
                self._code = None
                raise PairingError(
                    "This pairing code has expired or was already used. Run openellie pair again."
                )
            if not hmac.compare_digest(code.encode(), self._code.encode()):
                self._code_failures += 1
                if self._code_failures >= MAX_PAIRING_FAILURES:
                    self._code = None  # too many guesses: this code is gone
                raise PairingError("That pairing code is not right.")
            self._code = None  # single use
            if len(self._devices) >= MAX_DEVICES:
                raise PairingError(f"At most {MAX_DEVICES} devices. Remove one first.")
            token = secrets.token_urlsafe(32)
            device = Device(
                id=secrets.token_hex(4),
                name=clean_name(name),
                token_hash=_hash(token),
                created=now,
                last_seen=now,
            )
            self._devices[device.id] = device
            self._save()
            return device, token

    def pairing_open(self) -> bool:
        with self._lock:
            return self._code is not None and self._clock() <= self._code_expires

    # ----- tokens -----

    def verify(self, token: str) -> Device | None:
        """The device this token belongs to, or None."""
        if not token:
            return None
        digest = _hash(token)
        with self._lock:
            found = None
            for device in self._devices.values():
                if hmac.compare_digest(device.token_hash, digest):
                    found = device
            if found is not None:
                now = self._clock()
                found.last_seen = now
                if self._dirty_since is None:
                    self._dirty_since = now
                if now - self._dirty_since >= LAST_SEEN_WRITE_S:
                    self._save()
            return found

    def list(self) -> list[dict]:
        with self._lock:
            return [d.public() for d in sorted(self._devices.values(), key=lambda d: d.created)]

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            removed = self._devices.pop(device_id, None) is not None
            if removed:
                self._save()
            return removed

    # ----- storage -----

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        data = json.loads(self._path.read_text())
        for raw in data.get("devices", []):
            device = Device(**raw)
            self._devices[device.id] = device

    def _save(self) -> None:
        self._dirty_since = None
        if self._path is None:
            return
        body = json.dumps({"devices": [asdict(d) for d in self._devices.values()]}, indent=2)
        tmp = self._path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(body)
        os.replace(tmp, self._path)
        os.chmod(self._path, 0o600)
