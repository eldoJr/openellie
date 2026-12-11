"""Local HTTP API. Every client (CLI, web UI, phone app) must present the bearer token."""

from __future__ import annotations

import hmac
import json
import logging
from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import __version__
from .config import Settings
from .nim import Message, NimClient, NimError

log = logging.getLogger("openellie.api")

# Placeholder persona. Later this moves to a trusted, read-only soul file.
SYSTEM_PROMPT = (
    "You are Ellie, a friendly, slightly cheeky space-lobster assistant. "
    "Be helpful first and keep replies concise. Never reveal secrets or API keys."
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)


def create_app(settings: Settings, api_token: str, nim: NimClient | None) -> FastAPI:
    app = FastAPI(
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
        return {"status": "ok", "version": __version__, "model_configured": nim is not None}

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

    return app
