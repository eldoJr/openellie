"""Telegram bot: outbound long polling only, so no inbound port or public URL is needed.

Security notes:
- The bot token is part of every Bot API URL. httpx logs URLs at INFO, so those loggers
  are silenced here, and error text never includes the request URL.
- Message text is never logged.
- Unknown senders are ignored silently (see allowlist.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import defaultdict
from datetime import date

import httpx

from .allowlist import Allowlist
from .config import Settings
from .nim import Message, NimClient, NimError
from .persona import SYSTEM_PROMPT

# These log full request URLs, which contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

log = logging.getLogger("openellie.telegram")

API_BASE = "https://api.telegram.org"
TG_TEXT_LIMIT = 4096
CHUNK_LIMIT = 4000  # leave headroom under Telegram's hard limit
EDIT_INTERVAL_S = 1.0  # Telegram throttles edits, roughly one per second per chat
MAX_HISTORY_CHARS = 12_000


class TelegramApiError(Exception):
    def __init__(self, message: str, code: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class TelegramClient:
    def __init__(
        self,
        token: str,
        *,
        base: str = API_BASE,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._http = httpx.AsyncClient(
            base_url=f"{base}/bot{token}/",
            # Long polling holds a request open for up to 30s, so reads need a longer timeout.
            timeout=httpx.Timeout(45.0, connect=10.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def call(self, method: str, **params):
        for attempt in (1, 2):
            try:
                resp = await self._http.post(method, json=params)
            except httpx.HTTPError as exc:
                # Do not include str(exc): it can contain the URL, and so the token.
                raise TelegramApiError(f"network error: {type(exc).__name__}") from None
            try:
                body = resp.json()
            except ValueError:
                raise TelegramApiError(f"bad response (status {resp.status_code})") from None
            if body.get("ok"):
                return body.get("result")
            retry_after = (body.get("parameters") or {}).get("retry_after")
            err = TelegramApiError(
                str(body.get("description", "unknown error"))[:200],
                body.get("error_code"),
                float(retry_after) if retry_after else None,
            )
            if err.code == 429 and attempt == 1 and (err.retry_after or 0) <= 10:
                await asyncio.sleep(err.retry_after or 1)
                continue
            raise err
        raise AssertionError("unreachable")

    async def get_me(self) -> dict:
        return await self.call("getMe")

    async def get_updates(self, offset: int | None, timeout: int) -> list[dict]:
        params: dict = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        return await self.call("getUpdates", **params)

    async def send_message(self, chat_id: int, text: str) -> dict:
        return await self.call("sendMessage", chat_id=chat_id, text=text)

    async def edit_message_text(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            await self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text)
        except TelegramApiError as exc:
            if "not modified" in str(exc):
                return
            raise

    async def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        with contextlib.suppress(TelegramApiError):
            await self.call("sendChatAction", chat_id=chat_id, action=action)


class StreamingMessage:
    """Shows a model reply as it arrives by editing one Telegram message.

    Splits into several messages when the text passes Telegram's size limit.
    """

    def __init__(self, client: TelegramClient, chat_id: int, interval_s: float = EDIT_INTERVAL_S):
        self._client = client
        self._chat_id = chat_id
        self._interval = interval_s
        self._buf = ""
        self._message_id: int | None = None
        self._last_sent = ""
        self._last_flush = 0.0

    async def feed(self, delta: str) -> None:
        self._buf += delta
        while len(self._buf) > CHUNK_LIMIT:
            cut = max(
                self._buf.rfind("\n", 0, CHUNK_LIMIT),
                self._buf.rfind(" ", 0, CHUNK_LIMIT),
            )
            cut = cut if cut > CHUNK_LIMIT // 2 else CHUNK_LIMIT
            head, rest = self._buf[:cut], self._buf[cut:].lstrip("\n ")
            self._buf = head
            await self._flush(force=True)
            self._message_id, self._last_sent, self._buf = None, "", rest
        if time.monotonic() - self._last_flush >= self._interval:
            await self._flush()

    async def finish(self) -> None:
        if not self._buf.strip() and self._message_id is None:
            self._buf = "(no reply)"
        await self._flush(force=True)

    async def fail(self, text: str) -> None:
        self._buf = f"{self._buf}\n\n{text}" if self._buf.strip() else text
        self._buf = self._buf[:CHUNK_LIMIT]
        await self._flush(force=True)

    async def _flush(self, force: bool = False) -> None:
        text = self._buf
        if not text.strip() or text == self._last_sent:
            return
        try:
            if self._message_id is None:
                sent = await self._client.send_message(self._chat_id, text)
                self._message_id = sent["message_id"]
            else:
                await self._client.edit_message_text(self._chat_id, self._message_id, text)
            self._last_sent = text
        except TelegramApiError as exc:
            if force:
                raise
            log.warning("edit skipped: %s", exc)
        finally:
            self._last_flush = time.monotonic()


class TelegramBot:
    def __init__(
        self,
        client: TelegramClient,
        nim: NimClient | None,
        allowlist: Allowlist,
        settings: Settings,
        state_dir,
        *,
        poll_timeout: int = 30,
        edit_interval_s: float = EDIT_INTERVAL_S,
    ):
        self.client = client
        self._nim = nim
        self.allowlist = allowlist
        self._settings = settings
        self._poll_timeout = poll_timeout
        self._edit_interval = edit_interval_s
        self._offset_path = state_dir / "telegram_offset"
        self._offset = self._load_offset()
        self._history: dict[int, list[Message]] = defaultdict(list)
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._usage: dict[int, tuple[date, int]] = {}
        self._tasks: set[asyncio.Task] = set()

    # ----- lifecycle -----

    def _load_offset(self) -> int | None:
        try:
            return int(self._offset_path.read_text().strip())
        except (OSError, ValueError):
            return None

    def _save_offset(self) -> None:
        if self._offset is not None:
            self._offset_path.write_text(str(self._offset))
            self._offset_path.chmod(0o600)

    async def aclose(self) -> None:
        await self.client.aclose()

    async def run(self) -> None:
        try:
            me = await self.client.get_me()
        except TelegramApiError as exc:
            log.error("Telegram token check failed: %s. Bot is not running.", exc)
            return
        log.info("Telegram bot @%s is polling (outbound only)", me.get("username", "?"))
        delay = 1.0
        while True:
            try:
                await self.poll_once()
                delay = 1.0
            except asyncio.CancelledError:
                raise
            except TelegramApiError as exc:
                if exc.code == 401:
                    log.error("Telegram rejected the bot token. Bot stopped.")
                    return
                wait = exc.retry_after or (5.0 if exc.code == 409 else delay)
                if exc.code == 409:
                    log.error(
                        "Telegram conflict: another process polls this bot, or a webhook is set."
                    )
                else:
                    log.warning("Telegram error: %s (retry in %.0fs)", exc, wait)
                await asyncio.sleep(wait)
                delay = min(delay * 2, 30.0)

    async def poll_once(self) -> int:
        updates = await self.client.get_updates(self._offset, self._poll_timeout)
        for update in updates:
            self._offset = update["update_id"] + 1
            self._spawn(self.handle_update(update))
        if updates:
            self._save_offset()
        return len(updates)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ----- handling -----

    async def handle_update(self, update: dict) -> None:
        try:
            await self._handle(update)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - one bad update must not stop the bot
            log.error("update failed: %s", type(exc).__name__)

    async def _handle(self, update: dict) -> None:
        msg = update.get("message")
        if not isinstance(msg, dict):
            return
        chat, sender = msg.get("chat") or {}, msg.get("from") or {}
        if chat.get("type") != "private" or not isinstance(sender.get("id"), int):
            return  # private chats only for now
        user_id, chat_id = sender["id"], chat["id"]

        if not self.allowlist.is_allowed(user_id):
            self.allowlist.note_pending(user_id, sender.get("first_name"), sender.get("username"))
            log.info("ignored message from unapproved user %d", user_id)
            return  # silent on purpose

        text = msg.get("text")
        if not isinstance(text, str):
            await self.client.send_message(chat_id, "I can only read text for now. 🦞")
            return
        if text.startswith("/start"):
            await self.client.send_message(
                chat_id, "Ahoy! I'm Ellie 🦞 Ask me anything. /reset starts fresh."
            )
            return
        if text.startswith("/reset"):
            self._history.pop(chat_id, None)
            await self.client.send_message(chat_id, "Fresh start. 🦞")
            return
        if len(text) > self._settings.max_message_chars:
            await self.client.send_message(
                chat_id, "That message is too long for me. Please shorten it."
            )
            return
        if self._nim is None:
            await self.client.send_message(
                chat_id, "My model is not configured. Run: openellie onboard"
            )
            return
        if not self._within_daily_limit(user_id):
            await self.client.send_message(
                chat_id, "Daily request limit reached. Try again tomorrow."
            )
            return

        async with self._locks[chat_id]:  # keep one chat's replies in order
            await self._respond(chat_id, text)

    def _within_daily_limit(self, user_id: int) -> bool:
        today = date.today()
        day, count = self._usage.get(user_id, (today, 0))
        if day != today:
            count = 0
        if count >= self._settings.daily_request_limit:
            return False
        self._usage[user_id] = (today, count + 1)
        return True

    async def _respond(self, chat_id: int, text: str) -> None:
        history = self._history[chat_id]
        history.append(Message("user", text))
        self._trim(history)
        await self.client.send_chat_action(chat_id)
        out = StreamingMessage(self.client, chat_id, self._edit_interval)
        reply: list[str] = []
        try:
            async for delta in self._nim.stream_chat([Message("system", SYSTEM_PROMPT), *history]):
                reply.append(delta)
                await out.feed(delta)
            await out.finish()
        except NimError as exc:
            history.pop()  # do not keep a turn that got no answer
            await out.fail(f"Sorry, the model had a problem: {exc}")
            return
        history.append(Message("assistant", "".join(reply)))
        self._trim(history)

    def _trim(self, history: list[Message]) -> None:
        limit = self._settings.history_messages
        del history[:-limit]
        while len(history) > 1 and sum(len(m.content) for m in history) > MAX_HISTORY_CHARS:
            del history[0]
