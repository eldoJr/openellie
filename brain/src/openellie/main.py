"""Entry point: `openellie-brain`."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

import uvicorn

from .allowlist import Allowlist
from .api import create_app
from .audit import AuditLog
from .config import ConfigError, ensure_state_dir, load_settings, state_dir
from .memory import Memory
from .nim import NimClient
from .sandbox import Sandbox
from .secrets import get_nvidia_api_key, get_telegram_bot_token, load_or_create_api_token
from .telegram import TelegramBot, TelegramClient
from .tools.reminders import ReminderStore

log = logging.getLogger("openellie.main")


def make_sandbox(settings, state):
    """A working code sandbox, or None. It is only used after it proves it isolates code."""
    if not settings.code_tools_enabled or not Sandbox.available():
        return None

    def build() -> Sandbox:
        return Sandbox(
            state / "sandbox",
            timeout_s=settings.sandbox_timeout_s,
            max_output_bytes=settings.sandbox_max_output,
            max_memory_mb=settings.sandbox_memory_mb,
        )

    if asyncio.run(build().selftest()):  # a throwaway instance: the real one is created fresh
        log.info("Code sandbox ready (run_python is on, and always asks first)")
        return build()
    log.warning("Code sandbox self-test FAILED. run_python is off.")
    return None


def default_ui_dir() -> Path | None:
    """Built Angular app, if present: <repo>/web/dist/web/browser."""
    path = Path(__file__).resolve().parents[3] / "web" / "dist" / "web" / "browser"
    return path if path.is_dir() else None


def build_app():
    settings = load_settings()
    state = ensure_state_dir(state_dir())
    token = load_or_create_api_token(state)
    key = get_nvidia_api_key()
    if key:
        log.info("NVIDIA API key loaded (model: %s)", settings.model)
    else:
        log.warning(
            "No NVIDIA API key found in NVIDIA_API_KEY or the macOS Keychain. "
            "Run `openellie onboard`, then restart the brain."
        )
    nim = (
        NimClient(
            key,
            settings.base_url,
            settings.model,
            timeout_s=settings.request_timeout_s,
            max_retries=settings.max_retries,
            thinking=settings.thinking,
        )
        if key
        else None
    )
    audit = AuditLog(state / "audit.sqlite")
    pruned = audit.prune(settings.audit_retention_days)
    if pruned:
        log.info("pruned %d audit events older than %d days", pruned, settings.audit_retention_days)
    audit.record("service_started", model=settings.model, thinking=settings.thinking)
    memory = Memory(state / "memory.sqlite")
    expired = memory.prune(settings.memory_retention_days)
    if expired:
        log.info("pruned %d messages older than %d days", expired, settings.memory_retention_days)
    allowlist = Allowlist(state / "telegram_allowlist.json")
    tg_token = get_telegram_bot_token() if settings.telegram_enabled else None
    bot = (
        TelegramBot(
            TelegramClient(tg_token),
            nim,
            allowlist,
            settings,
            state,
            audit=audit,
            memory=memory,
            reminders=ReminderStore(state / "reminders.sqlite"),
            sandbox=make_sandbox(settings, state),
        )
        if tg_token
        else None
    )
    if not settings.telegram_enabled:
        log.info("Telegram is switched off in config.toml (telegram_enabled = false)")
    elif bot is None:
        log.info("No Telegram bot token found. Telegram is off. Run: openellie telegram")
    elif not allowlist.allowed():
        log.warning(
            "Telegram is on but nobody is approved yet. Message the bot, then run: openellie allow <id>"
        )
    ui = default_ui_dir()
    log.info(
        "Web UI: %s",
        f"http://{settings.host}:{settings.port}/" if ui else "not built (cd web && npm run build)",
    )
    return settings, create_app(
        settings,
        token,
        nim,
        bot=bot,
        allowlist=allowlist,
        audit=audit,
        memory=memory,
        ui_dir=default_ui_dir(),
    )


LOG_FORMAT = "%(asctime)s %(name)s %(message)s"
LOG_MAX_BYTES = 10_000_000
LOG_BACKUPS = 3


class PrivateRotatingFileHandler(RotatingFileHandler):
    """Rotates like its parent, but every log file it creates is owner-only (0600).

    The parent opens new files with the process umask, so a file recreated after rotation
    could become readable by other users. Logs can hold user IDs and error details.
    """

    def _open(self):
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.fchmod(fd, 0o600)  # also tightens a file that already existed
        return os.fdopen(fd, "a", encoding=self.encoding, errors=self.errors)


def configure_logging(
    path: Path | None, *, max_bytes: int = LOG_MAX_BYTES, backups: int = LOG_BACKUPS
) -> logging.Handler:
    """Log to the console, or to a file the brain rotates itself (set by the service).

    The service sets OPENELLIE_LOG_FILE. Rotating here, rather than only when the service is
    installed, keeps the log from growing for as long as the brain runs.
    """
    if path is None:
        handler: logging.Handler = logging.StreamHandler()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.parent.chmod(0o700)
        handler = PrivateRotatingFileHandler(
            path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
        )
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    return handler


def run() -> None:
    log_file = os.environ.get("OPENELLIE_LOG_FILE")
    configure_logging(Path(log_file) if log_file else None)
    try:
        settings, app = build_app()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    # log_config=None: uvicorn's own lines go through the handler set up above.
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info", log_config=None)


if __name__ == "__main__":
    run()
