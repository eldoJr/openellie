"""Secret lookup. Never logs or prints secret values.

Order: environment variable, then the macOS Keychain (written by the Rust CLI).
Reading uses `security find-generic-password -w`, which prints the value to a pipe,
not to the command line, so it does not appear in `ps` output.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from pathlib import Path

KEYCHAIN_SERVICE = "openellie"
NVIDIA_ACCOUNT = "nvidia_api_key"
TELEGRAM_ACCOUNT = "telegram_bot_token"


def _keychain_get(service: str, account: str) -> str | None:
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", service, "-a", account, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            # Only what `security` needs to find the login keychain, none of our secrets.
            env={"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "")},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def get_nvidia_api_key() -> str | None:
    return os.environ.get("NVIDIA_API_KEY") or _keychain_get(KEYCHAIN_SERVICE, NVIDIA_ACCOUNT)


def get_telegram_bot_token() -> str | None:
    return os.environ.get("TELEGRAM_BOT_TOKEN") or _keychain_get(KEYCHAIN_SERVICE, TELEGRAM_ACCOUNT)


def load_or_create_api_token(state: Path) -> str:
    """Bearer token that local clients (CLI, web UI, phone) must present.

    Stored in the state dir with 0600 permissions.
    """
    path = state / "api_token"
    if path.exists():
        path.chmod(0o600)
        token = path.read_text().strip()
        if token:
            return token
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token)
    return token


def redact(text: str, *secret_values: str | None) -> str:
    """Replace known secret values, and anything shaped like an NVIDIA key, in text."""
    import re

    for value in secret_values:
        if value:
            text = text.replace(value, "[redacted]")
    text = re.sub(r"nvapi-[A-Za-z0-9_\-]{8,}", "[redacted]", text)
    return re.sub(r"\b\d{6,}:[A-Za-z0-9_\-]{30,}", "[redacted]", text)
