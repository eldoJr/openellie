"""Local HTTP API. Every client (CLI, web UI, phone app) must present the bearer token."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .allowlist import Allowlist
from .audit import AuditLog
from .config import Settings
from .memory import Memory
from .nim import Message, NimClient, NimError
from .persona import Persona
from .policy import Policy
from .router import ModelRouter
from .telegram import TelegramBot

log = logging.getLogger("openellie.api")


# Chat history for the web UI lives under one reserved chat id. Telegram chat ids are
# positive for private chats, so -1 cannot collide with them.
WEB_CHAT_ID = -1
WEB_USER_ID = -1  # the web UI's own quota, separate from any Telegram user
# Requests are small JSON; refuse big bodies before they are read or parsed.
MAX_BODY_BYTES = 64 * 1024
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'; object-src 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _hostname(host_header: str) -> str:
    if host_header.startswith("["):  # IPv6 literal, e.g. [::1]:8787
        return host_header.split("]")[0] + "]"
    return host_header.split(":")[0]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)


class AllowRequest(BaseModel):
    user_id: int = Field(gt=0)


def create_app(
    settings: Settings,
    api_token: str,
    nim: NimClient | None,
    *,
    bot: TelegramBot | None = None,
    allowlist: Allowlist | None = None,
    audit: AuditLog | None = None,
    memory: Memory | None = None,
    ui_dir: Path | None = None,
    persona: Persona | None = None,
) -> FastAPI:
    router = ModelRouter(nim, settings, audit) if nim else None
    persona = persona or Persona(None)
    # The same per-minute and daily limits as Telegram, so the NVIDIA quota is protected
    # on every path to the model.
    web_policy = Policy(settings, allowlist, audit or AuditLog(None))

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(bot.run()) if bot else None
        yield
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if bot:
            await bot.aclose()
        if nim:
            await nim.aclose()

    app = FastAPI(
        lifespan=lifespan,
        title="openellie brain",
        version=__version__,
        docs_url=None,  # no Swagger UI, redoc or openapi.json: smaller surface
        redoc_url=None,
        openapi_url=None,
    )
    bearer = HTTPBearer(auto_error=False)
    # The UI is served from this same origin, so its own address is always allowed.
    allowed_origins = set(settings.allowed_origins) | {
        f"http://127.0.0.1:{settings.port}",
        f"http://localhost:{settings.port}",
    }

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Host check: stops DNS-rebinding, where a hostile site resolves its name to 127.0.0.1.
        if _hostname(request.headers.get("host", "")) not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "invalid host"}, status_code=400)
        # Origin check: blocks browsers on other sites. Non-browser clients send no Origin.
        origin = request.headers.get("origin")
        if origin is not None and origin not in allowed_origins:
            return JSONResponse({"detail": "origin not allowed"}, status_code=403)
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if "chunked" in request.headers.get("transfer-encoding", "").lower():
                return JSONResponse({"detail": "length required"}, status_code=411)
            try:
                length = int(request.headers.get("content-length") or 0)
            except ValueError:
                return JSONResponse({"detail": "bad content length"}, status_code=400)
            if length > MAX_BODY_BYTES:
                return JSONResponse({"detail": "request too large"}, status_code=413)
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        if request.url.path.startswith(("/v1/", "/health")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def require_token(
        creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    ) -> None:
        supplied = creds.credentials if creds else ""
        if not hmac.compare_digest(supplied.encode(), api_token.encode()):
            raise HTTPException(status_code=401, detail="unauthorized")

    @app.get("/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "version": __version__,
            "model_configured": nim is not None,
            "telegram_configured": bot is not None,
        }

    @app.get("/v1/ping", dependencies=[Depends(require_token)])
    async def ping() -> dict:
        return {"ok": True}

    @app.post("/v1/chat", dependencies=[Depends(require_token)])
    async def chat(body: ChatRequest) -> StreamingResponse:
        if router is None:
            raise HTTPException(503, "No NVIDIA API key configured. Run: openellie onboard")
        if len(body.message) > settings.max_message_chars:
            raise HTTPException(413, "message too long")
        decision = web_policy.admit(WEB_USER_ID, body.message)
        if not decision.allowed:
            raise HTTPException(429, decision.reply or "limit reached")

        history = memory.history(WEB_CHAT_ID, settings.history_messages, 12_000) if memory else []
        messages = [
            Message("system", persona.system_prompt()),
            *history,
            Message("user", body.message),
        ]

        async def events() -> AsyncIterator[str]:
            reply: list[str] = []
            try:
                async for delta in router.reply(messages):
                    reply.append(delta)
                    yield f"data: {json.dumps({'delta': delta})}\n\n"
            except NimError as exc:
                yield f"event: error\ndata: {json.dumps({'error': str(exc)})}\n\n"
                return
            answer = "".join(reply)
            if memory:
                memory.add_exchange(WEB_CHAT_ID, body.message, answer)
            if audit:
                audit.record("web_reply", chars_in=len(body.message), chars_out=len(answer))
            yield "data: [DONE]\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/v1/chat/history", dependencies=[Depends(require_token)])
    async def chat_history() -> dict:
        msgs = memory.history(WEB_CHAT_ID, 100, 100_000) if memory else []
        return {"messages": [{"role": m.role, "content": m.content} for m in msgs]}

    @app.delete("/v1/chat/history", dependencies=[Depends(require_token)])
    async def chat_history_clear() -> dict:
        removed = memory.clear_history(WEB_CHAT_ID) if memory else 0
        if audit:
            audit.record("web_history_reset", removed=removed)
        return {"removed": removed}

    def need_allowlist() -> Allowlist:
        if allowlist is None:
            raise HTTPException(503, "allow-list unavailable")
        return allowlist

    @app.get("/v1/telegram/pending", dependencies=[Depends(require_token)])
    async def telegram_pending() -> dict:
        return {"pending": need_allowlist().pending()}

    @app.get("/v1/telegram/allowed", dependencies=[Depends(require_token)])
    async def telegram_allowed() -> dict:
        return {"allowed": need_allowlist().allowed()}

    @app.post("/v1/telegram/allow", dependencies=[Depends(require_token)])
    async def telegram_allow(body: AllowRequest) -> dict:
        need_allowlist().allow(body.user_id)
        if audit:
            audit.record("approved", user_id=body.user_id, by="terminal")
        log.info("approved telegram user %d", body.user_id)
        return {"allowed": body.user_id}

    @app.delete("/v1/telegram/allow/{user_id}", dependencies=[Depends(require_token)])
    async def telegram_deny(user_id: int) -> dict:
        removed = need_allowlist().deny(user_id)
        if audit:
            audit.record("removed", user_id=user_id, existed=removed, by="terminal")
        log.info("removed telegram user %d", user_id)
        return {"removed": removed}

    @app.get("/v1/audit", dependencies=[Depends(require_token)])
    async def audit_recent(limit: int = 50) -> dict:
        if audit is None:
            raise HTTPException(503, "audit log unavailable")
        return {"events": audit.recent(limit)}

    if ui_dir is not None and ui_dir.is_dir():
        # Mounted last so every API route above wins. Hash routing means no SPA fallback is needed.
        app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")

    return app
