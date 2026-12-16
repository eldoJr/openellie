"""The web UI's chat: the same agent, tools and approval rules as Telegram, over SSE.

Events on the stream, in order of appearance:
  data: {"delta": "..."}                       a piece of the reply
  event: tool      data: {"name", "phase"}     a tool started ("start") or ended
                                               ("ok", "error" or "declined"); never arguments
  event: approval  data: {"id", "tool", ...}   Ellie wants to do something and waits for
                                               POST /v1/approvals/{id}
  event: approval_done data: {"id", "outcome"} "approved", "cancelled" or "expired"
  event: error     data: {"error": "..."}      the turn failed; nothing was stored
  data: [DONE]                                 the turn finished and was stored
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path

from .agent import TOOLS_PROMPT, Agent, ConfirmRequest
from .approvals import ApprovalCenter, PendingApproval
from .audit import AuditLog
from .config import Settings
from .language import AddressFilter, address_note, turn_language, wants_translation
from .memory import Memory
from .nim import Message, NimError
from .persona import Persona
from .router import ModelRouter
from .tools import ToolContext, default_registry
from .tools.files import ensure_workspace
from .tools.mac import MacControl
from .tools.pim import PimHelper
from .tools.recall import recall_block
from .tools.reminders import ReminderStore
from .tools.web import SafeFetcher

log = logging.getLogger("openellie.webchat")

# Chat history for the web UI lives under one reserved chat id. Telegram chat ids are
# positive for private chats, so -1 cannot collide with them.
WEB_CHAT_ID = -1
WEB_USER_ID = -1  # the web UI's own quota and notes, separate from any Telegram user
MAX_HISTORY_CHARS = 12_000
BUSY = "Ellie is still answering another message. Wait for it to finish, or stop it."


def sse(kind: str, data: object) -> str:
    if kind == "delta":
        return f"data: {json.dumps({'delta': data})}\n\n"
    if kind == "done":
        return "data: [DONE]\n\n"
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n"


class WebChat:
    def __init__(
        self,
        settings: Settings,
        router: ModelRouter,
        approvals: ApprovalCenter,
        *,
        memory: Memory,
        audit: AuditLog,
        persona: Persona,
        workspace: Path | None = None,
        sandbox: object | None = None,
        search: object | None = None,
        admit_tool: Callable[[int], bool] = lambda user_id: True,
        mac: MacControl | None = None,
        pim: PimHelper | None = None,
    ):
        self._settings = settings
        self._router = router
        self._approvals = approvals
        self._memory = memory
        self._audit = audit
        self._persona = persona
        self._sandbox = sandbox
        self._search = search
        self._busy = False
        self._workspace = ensure_workspace(workspace) if workspace is not None else None
        self._fetcher = SafeFetcher(max_bytes=settings.web_fetch_max_bytes)
        self._no_reminders = ReminderStore(None)  # the reminder tools are not offered here
        # Tools need the private workspace folder. Reminders are left out: they are
        # delivered as Telegram messages, and the web UI has no way to receive them.
        self.agent = (
            Agent(
                router,
                default_registry(settings, sandbox, search, reminders=False, mac=mac, pim=pim),
                settings,
                audit,
                admit_tool=admit_tool,
            )
            if settings.tools_enabled and self._workspace is not None
            else None
        )

    @property
    def tools(self) -> list[str]:
        return self.agent.registry.names() if self.agent else []

    async def stream(self, text: str) -> AsyncIterator[str]:
        # No await between the check and the set, so two requests cannot both get in.
        if self._busy:
            yield sse("error", {"error": BUSY})
            return
        self._busy = True
        stream_id = secrets.token_hex(8)
        queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()
        task: asyncio.Task | None = None
        try:
            task = asyncio.create_task(self._produce(text, stream_id, queue))
            while True:
                kind, data = await queue.get()
                if kind == "end":
                    break
                yield sse(kind, data)
        finally:
            # The tab may have closed or pressed Stop. Stop the work and drop its questions.
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            self._approvals.withdraw(stream_id)
            self._busy = False

    def _messages(self, text: str) -> tuple[list[Message], bool, str | None]:
        cfg = self._settings
        history, carried = self._memory.history_with_taint(
            WEB_CHAT_ID, cfg.history_messages, MAX_HISTORY_CHARS
        )
        lang = turn_language(text, history)
        system = self._persona.system_prompt() + self._memory.notes_prompt(WEB_USER_ID)
        if cfg.auto_recall:
            hits = self._memory.recall(
                WEB_CHAT_ID, text, skip_recent=cfg.history_messages, limit=cfg.recall_max
            )
            system += recall_block(hits, datetime.now().astimezone().tzinfo)
        if self.agent is not None:
            now = datetime.now().astimezone()
            system += (
                f"{TOOLS_PROMPT}\nCurrent local time: {now:%A %Y-%m-%d %H:%M} ({now.tzname()})."
            )
        system += "\n\n" + address_note(lang)
        return [Message("system", system), *history, Message("user", text)], carried, lang

    async def _produce(self, text: str, stream_id: str, queue: asyncio.Queue) -> None:
        put = queue.put_nowait
        try:
            messages, carried, lang = self._messages(text)
            if self.agent is not None:
                routed = self.agent.run(
                    messages,
                    self._context(),
                    self._confirmer(stream_id, put),
                    # Tainted from the start if recent history holds an answer written
                    # after reading outside content.
                    untrusted_input=carried,
                    taint_source="an earlier answer that used outside content",
                    language=lang,
                    observe=lambda tool, phase: put(("tool", {"name": tool, "phase": phase})),
                )
            else:
                routed = self._router.reply(messages)
            reply: list[str] = []
            address = AddressFilter(lang, skip=wants_translation(text))
            async for delta in routed:
                if piece := address.feed(delta):
                    reply.append(piece)
                    put(("delta", piece))
            if tail := address.flush():
                reply.append(tail)
                put(("delta", tail))
            answer = "".join(reply)
            self._memory.add_exchange(
                WEB_CHAT_ID, text, answer, tainted=getattr(routed, "read_untrusted", False)
            )
            self._audit.record(
                "web_reply",
                chars_in=len(text),
                chars_out=len(answer),
                tools=getattr(routed, "tool_calls", 0),
            )
            put(("done", None))
        except NimError as exc:
            put(("error", {"error": str(exc)}))
        except Exception as exc:  # noqa: BLE001 - report, do not leave the stream hanging
            log.error("web chat failed: %s", type(exc).__name__)
            put(("error", {"error": "Something went wrong in the brain. See its log."}))
        finally:
            put(("end", None))

    def _context(self) -> ToolContext:
        assert self._workspace is not None
        return ToolContext(
            user_id=WEB_USER_ID,
            chat_id=WEB_CHAT_ID,
            settings=self._settings,
            memory=self._memory,
            reminders=self._no_reminders,
            workspace=self._workspace,
            fetcher=self._fetcher,
            now=lambda: datetime.now().astimezone(),
            sandbox=self._sandbox,
            search=self._search,
        )

    def _confirmer(self, stream_id: str, put: Callable[[tuple[str, object]], None]):
        async def confirm(req: ConfirmRequest) -> bool:
            async def announce(entry: PendingApproval) -> None:
                put(("approval", entry.public()))

            approved, outcome, approval_id = await self._approvals.ask(req, stream_id, announce)
            put(("approval_done", {"id": approval_id, "outcome": outcome}))
            self._audit.record(
                "tool_confirm", user_id=WEB_USER_ID, tool=req.tool, approved=approved, via="web"
            )
            return approved

        return confirm
