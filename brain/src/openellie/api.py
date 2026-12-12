"""Local HTTP API. Every client (CLI, web UI, phone app) must present the bearer token."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .allowlist import Allowlist
from .approvals import ApprovalCenter
from .audit import AuditLog
from .backup import BackupError, create_backup, due, list_backups
from .config import Settings
from .devices import Device, DeviceStore, PairingError
from .memory import Memory
from .nim import NimClient
from .persona import Persona
from .policy import Policy
from .router import ModelRouter
from .telegram import TelegramBot
from .webchat import WEB_CHAT_ID, WEB_USER_ID, WebChat

log = logging.getLogger("openellie.api")


__all__ = ["WEB_CHAT_ID", "WEB_USER_ID", "create_app"]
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


class DecisionRequest(BaseModel):
    approve: bool


class PairRequest(BaseModel):
    code: str = Field(min_length=1, max_length=100)
    name: str = Field(default="iPhone", max_length=200)


PAIR_ATTEMPTS_PER_MINUTE = 10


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
    workspace: Path | None = None,
    sandbox: object | None = None,
    search: object | None = None,
    devices: DeviceStore | None = None,
    state_dir: Path | None = None,
    mac: object | None = None,
    pim: object | None = None,
) -> FastAPI:
    """`workspace` turns on tools in the web chat (they need the private workspace folder)."""
    router = ModelRouter(nim, settings, audit) if nim else None
    persona = persona or Persona(None)
    # The same per-minute and daily limits as Telegram, so the NVIDIA quota is protected
    # on every path to the model.
    web_policy = Policy(settings, allowlist, audit or AuditLog(None))
    approvals = ApprovalCenter(settings.confirm_timeout_s)
    web_chat = (
        WebChat(
            settings,
            router,
            approvals,
            memory=memory or Memory(None),
            audit=audit or AuditLog(None),
            persona=persona,
            workspace=workspace,
            sandbox=sandbox,
            search=search,
            admit_tool=web_policy.admit_tool,
            mac=mac,
            pim=pim,
        )
        if router
        else None
    )

    async def make_backup() -> Path:
        assert state_dir is not None
        path = await asyncio.to_thread(create_backup, state_dir, settings.backup_keep)
        if audit:
            audit.record("backup_created", bytes=path.stat().st_size)
        return path

    async def backup_loop() -> None:
        """Check hourly; back up when the newest backup is a day old."""
        while True:
            try:
                if state_dir is not None and due(state_dir):
                    path = await make_backup()
                    log.info("daily backup written: %s", path.name)
            except (BackupError, OSError, sqlite3.Error) as exc:
                log.error("daily backup failed: %s", type(exc).__name__)
            await asyncio.sleep(3600)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        task = asyncio.create_task(bot.run()) if bot else None
        backups = (
            asyncio.create_task(backup_loop())
            if settings.auto_backup and state_dir is not None
            else None
        )
        yield
        if backups:
            backups.cancel()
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
    # Paired phones reach the brain through `tailscale serve`, which sends the Mac's
    # *.ts.net name as Host. Only names from config.toml are added.
    allowed_hosts = ALLOWED_HOSTS | settings.extra_hosts()
    pair_attempts: list[float] = []
    allowed_origins = set(settings.allowed_origins) | {
        f"http://127.0.0.1:{settings.port}",
        f"http://localhost:{settings.port}",
    }

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Host check: stops DNS-rebinding, where a hostile site resolves its name to 127.0.0.1.
        if _hostname(request.headers.get("host", "")).lower() not in allowed_hosts:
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
    ) -> Device | None:
        """Any valid caller: the main API token (returns None) or a paired device."""
        supplied = creds.credentials if creds else ""
        if hmac.compare_digest(supplied.encode(), api_token.encode()):
            return None
        device = devices.verify(supplied) if devices else None
        if device is None:
            raise HTTPException(status_code=401, detail="unauthorized")
        return device

    def owner_only(caller: Device | None = Depends(require_token)) -> None:
        """Routes that manage the brain itself: the Mac's own token only, never a phone."""
        if caller is not None:
            raise HTTPException(status_code=403, detail="Only the Mac can do this.")

    def need_devices() -> DeviceStore:
        if devices is None:
            raise HTTPException(503, "device pairing unavailable")
        return devices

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

    @app.get("/v1/status", dependencies=[Depends(require_token)])
    async def status() -> dict:
        return {
            "version": __version__,
            "model": settings.model if nim else None,
            "heavy_model": settings.heavy_model if nim else None,
            "telegram": bot is not None,
            "tools": web_chat.tools if web_chat else [],
            "web_search": search is not None and settings.web_tools_enabled,
            "code_sandbox": sandbox is not None and settings.code_tools_enabled,
            "pending_approvals": len(approvals.pending()),
        }

    @app.post("/v1/chat", dependencies=[Depends(require_token)])
    async def chat(body: ChatRequest) -> StreamingResponse:
        if web_chat is None:
            raise HTTPException(503, "No NVIDIA API key configured. Run: openellie onboard")
        if len(body.message) > settings.max_message_chars:
            raise HTTPException(413, "message too long")
        decision = web_policy.admit(WEB_USER_ID, body.message)
        if not decision.allowed:
            raise HTTPException(429, decision.reply or "limit reached")
        return StreamingResponse(web_chat.stream(body.message), media_type="text/event-stream")

    @app.get("/v1/approvals", dependencies=[Depends(require_token)])
    async def approvals_pending() -> dict:
        return {"approvals": approvals.pending()}

    @app.post("/v1/approvals/{approval_id}", dependencies=[Depends(require_token)])
    async def approvals_decide(approval_id: str, body: DecisionRequest) -> dict:
        # The id is the only thing a client sends back: what runs was stored when Ellie asked.
        if approvals.decide(approval_id, body.approve) == "unknown":
            raise HTTPException(404, "This request has expired or was already answered.")
        return {"id": approval_id, "approved": body.approve}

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

    @app.get("/v1/telegram/pending", dependencies=[Depends(owner_only)])
    async def telegram_pending() -> dict:
        return {"pending": need_allowlist().pending()}

    @app.get("/v1/telegram/allowed", dependencies=[Depends(owner_only)])
    async def telegram_allowed() -> dict:
        return {"allowed": need_allowlist().allowed()}

    @app.post("/v1/telegram/allow", dependencies=[Depends(owner_only)])
    async def telegram_allow(body: AllowRequest) -> dict:
        need_allowlist().allow(body.user_id)
        if audit:
            audit.record("approved", user_id=body.user_id, by="terminal")
        log.info("approved telegram user %d", body.user_id)
        return {"allowed": body.user_id}

    @app.delete("/v1/telegram/allow/{user_id}", dependencies=[Depends(owner_only)])
    async def telegram_deny(user_id: int) -> dict:
        removed = need_allowlist().deny(user_id)
        if audit:
            audit.record("removed", user_id=user_id, existed=removed, by="terminal")
        log.info("removed telegram user %d", user_id)
        return {"removed": removed}

    @app.get("/v1/audit", dependencies=[Depends(owner_only)])
    async def audit_recent(limit: int = 50) -> dict:
        if audit is None:
            raise HTTPException(503, "audit log unavailable")
        return {"events": audit.recent(limit)}

    # ----- paired devices -----

    @app.post("/v1/pair/start", dependencies=[Depends(owner_only)])
    async def pair_start() -> dict:
        code, ttl = need_devices().start_pairing()
        if audit:
            audit.record("pairing_started")
        return {"code": code, "expires_in": ttl, "url": settings.public_url or None}

    @app.post("/v1/pair")
    async def pair(body: PairRequest) -> dict:
        # No token yet: the one-time code is the proof. Guessing is capped twice over:
        # per minute here, and per code in the store.
        store = need_devices()
        now = time.monotonic()
        pair_attempts[:] = [t for t in pair_attempts if now - t < 60]
        if len(pair_attempts) >= PAIR_ATTEMPTS_PER_MINUTE:
            raise HTTPException(429, "Too many pairing attempts. Wait a minute.")
        pair_attempts.append(now)
        try:
            device, token = store.complete_pairing(body.code, body.name)
        except PairingError as exc:
            if audit:
                audit.record("pairing_failed")
            raise HTTPException(400, str(exc)) from None
        if audit:
            audit.record("device_paired", device=device.id)
        log.info("paired device %s", device.id)
        return {"device": device.public(), "token": token}

    @app.get("/v1/devices", dependencies=[Depends(owner_only)])
    async def devices_list() -> dict:
        return {"devices": need_devices().list()}

    @app.delete("/v1/devices/self")
    async def devices_forget_self(caller: Device | None = Depends(require_token)) -> dict:
        """A phone's "Forget this device": it can revoke its own token, nothing else."""
        if caller is None:
            raise HTTPException(400, "This token is not a device token.")
        need_devices().revoke(caller.id)
        if audit:
            audit.record("device_revoked", device=caller.id, by="device")
        return {"removed": True}

    @app.delete("/v1/devices/{device_id}", dependencies=[Depends(owner_only)])
    async def devices_revoke(device_id: str) -> dict:
        removed = need_devices().revoke(device_id)
        if audit:
            audit.record("device_revoked", device=device_id, existed=removed, by="terminal")
        return {"removed": removed}

    # ----- backups -----

    @app.post("/v1/backup", dependencies=[Depends(owner_only)])
    async def backup_now() -> dict:
        if state_dir is None:
            raise HTTPException(503, "backups unavailable")
        try:
            path = await make_backup()
        except (BackupError, OSError, sqlite3.Error) as exc:
            raise HTTPException(500, f"Backup failed ({type(exc).__name__}).") from None
        return {"path": str(path), "bytes": path.stat().st_size}

    @app.get("/v1/backups", dependencies=[Depends(owner_only)])
    async def backups_list() -> dict:
        items = list_backups(state_dir) if state_dir else []
        return {
            "backups": [
                {"path": str(p), "bytes": p.stat().st_size, "created": p.stat().st_mtime}
                for p in reversed(items)
            ]
        }

    if ui_dir is not None and ui_dir.is_dir():
        # Mounted last so every API route above wins. Hash routing means no SPA fallback is needed.
        app.mount("/", StaticFiles(directory=ui_dir, html=True), name="ui")

    return app
