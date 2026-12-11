"""Local HTTP API. Every client (CLI, web UI, phone app) must present the bearer token."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import __version__
from .allowlist import Allowlist
from .audit import AuditLog
from .config import Settings
from .nim import Message, NimClient, NimError
from .persona import SYSTEM_PROMPT
from .telegram import TelegramBot

log = logging.getLogger("openellie.api")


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
) -> FastAPI:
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
    allowed_origins = set(settings.allowed_origins)

    @app.middleware("http")
    async def origin_check(request: Request, call_next):
        # Block browsers on other sites from calling us. Non-browser clients send no Origin.
        origin = request.headers.get("origin")
        if origin is not None and origin not in allowed_origins:
            return JSONResponse({"detail": "origin not allowed"}, status_code=403)
        return await call_next(request)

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

    @app.post("/v1/chat", dependencies=[Depends(require_token)])
    async def chat(body: ChatRequest) -> StreamingResponse:
        if nim is None:
            raise HTTPException(503, "No NVIDIA API key configured. Run: openellie onboard")
        if len(body.message) > settings.max_message_chars:
            raise HTTPException(413, "message too long")

        messages = [Message("system", SYSTEM_PROMPT), Message("user", body.message)]

        async def events() -> AsyncIterator[str]:
            try:
                async for delta in nim.stream_chat(messages):
                    yield f"data: {json.dumps({'delta': delta})}\n\n"
                yield "data: [DONE]\n\n"
            except NimError as exc:
                yield f"event: error\ndata: {json.dumps({'error': str(exc)})}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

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

    return app
