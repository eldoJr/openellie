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

import httpx

from .allowlist import Allowlist
from .audit import AuditLog
from .config import Settings
from .memory import Memory, NoteError
from .nim import Message, NimClient, NimError
from .persona import SYSTEM_PROMPT
from .policy import Policy

# These log full request URLs, which contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

log = logging.getLogger("openellie.telegram")

API_BASE = "https://api.telegram.org"
TG_TEXT_LIMIT = 4096
CHUNK_LIMIT = 4000  # leave headroom under Telegram's hard limit
HELP_TEXT = (
    "Ahoy! I'm Ellie 🦞 Ask me anything.\n\n"
    "/remember <text> saves a note about you\n"
    "/notes lists your notes\n"
    "/forget <number> deletes a note\n"
    "/reset clears our conversation"
)
EDIT_INTERVAL_S = 1.0  # Telegram throttles edits, roughly one per second per chat
MAX_HISTORY_CHARS = 12_000
MAX_NOTE_LIST_CHARS = 3500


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
        audit: AuditLog | None = None,
        memory: Memory | None = None,
    ):
        self.client = client
        self._nim = nim
        self.allowlist = allowlist
        self._settings = settings
        self._poll_timeout = poll_timeout
        self._edit_interval = edit_interval_s
        self._offset_path = state_dir / "telegram_offset"
        self._offset = self._load_offset()
        self.memory = memory or Memory(None)
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.audit = audit or AuditLog(None)
        self._policy = Policy(settings, allowlist, self.audit)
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
        self.audit.record("bot_started", bot=me.get("username", "?"))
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

        if not self._policy.is_approved(user_id):
            self.allowlist.note_pending(user_id, sender.get("first_name"), sender.get("username"))
            log.info("ignored message from unapproved user %d", user_id)
            return  # silent on purpose

        text = msg.get("text")
        if not isinstance(text, str):
            await self.client.send_message(chat_id, "I can only read text for now. 🦞")
            return
        command, _, arg = text.partition(" ")
        is_command = command.startswith("/")
        if is_command and await self._command(
            chat_id, user_id, command.split("@")[0].lower(), arg.strip()
        ):
            return

        if self._nim is None:
            await self.client.send_message(
                chat_id, "My model is not configured. Run: openellie onboard"
            )
            return
        decision = self._policy.admit(user_id, text)
        if not decision.allowed:
            if decision.reply:
                await self.client.send_message(chat_id, decision.reply)
            return

        async with self._locks[chat_id]:  # keep one chat's replies in order
            await self._respond(chat_id, user_id, text)

    async def _command(self, chat_id: int, user_id: int, command: str, arg: str) -> bool:
        """Handle a slash command. Returns True if the text was a known command."""
        send = self.client.send_message
        if command == "/start" or command == "/help":
            await send(chat_id, HELP_TEXT)
        elif command == "/reset":
            self.memory.clear_history(chat_id)
            self.audit.record("history_reset", user_id=user_id)
            await send(chat_id, "Fresh start. I forgot our conversation, but not your notes. 🦞")
        elif command == "/remember":
            try:
                number = self.memory.add_note(user_id, arg)
            except NoteError as exc:
                await send(chat_id, str(exc))
            else:
                self.audit.record("note_added", user_id=user_id, number=number)
                await send(chat_id, f"Got it. Saved as note {number}. 🦞")
        elif command == "/notes":
            notes = self.memory.notes(user_id)
            if not notes:
                await send(chat_id, "No notes yet. Save one with /remember <text>.")
            else:
                text = "\n".join(f"{i}. {n}" for i, n in enumerate(notes, 1))
                await send(chat_id, text[:MAX_NOTE_LIST_CHARS])
        elif command == "/forget":
            if arg.isdigit() and self.memory.delete_note(user_id, int(arg)):
                self.audit.record("note_deleted", user_id=user_id, number=int(arg))
                await send(chat_id, f"Forgot note {arg}.")
            else:
                await send(chat_id, "Use /forget <number>. See the numbers with /notes.")
        else:
            return False
        return True

    async def _respond(self, chat_id: int, user_id: int, text: str) -> None:
        history = self.memory.history(chat_id, self._settings.history_messages, MAX_HISTORY_CHARS)
        system = SYSTEM_PROMPT + self.memory.notes_prompt(user_id)
        messages = [Message("system", system), *history, Message("user", text)]
        await self.client.send_chat_action(chat_id)
        out = StreamingMessage(self.client, chat_id, self._edit_interval)
        reply: list[str] = []
        try:
            async for delta in self._nim.stream_chat(messages):
                reply.append(delta)
                await out.feed(delta)
            await out.finish()
        except NimError as exc:
            # Nothing is stored for a turn that got no answer.
            self.audit.record("model_error", user_id=user_id, status=exc.status, error=str(exc))
            await out.fail(f"Sorry, the model had a problem: {exc}")
            return
        answer = "".join(reply)
        self.memory.add_exchange(chat_id, text, answer)
        self.audit.record("reply", user_id=user_id, chars_in=len(text), chars_out=len(answer))
