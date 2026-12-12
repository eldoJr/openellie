import json
import stat
from datetime import date, timedelta

from fastapi.testclient import TestClient

from openellie.allowlist import Allowlist
from openellie.api import create_app
from openellie.audit import AuditLog
from openellie.config import Settings
from openellie.policy import IGNORED_LOG_INTERVAL_S, Policy

from .test_telegram import OWNER, STRANGER, make, msg


class Clock:
    def __init__(self):
        self.t = 1000.0
        self.day = date(2026, 1, 1)

    def now(self):
        return self.t

    def today(self):
        return self.day


def policy(tmp_path, **settings):
    clock = Clock()
    allow = Allowlist(tmp_path / "a.json")
    allow.allow(OWNER)
    audit = AuditLog(None)
    p = Policy(Settings(**settings), allow, audit, clock=clock.now, today=clock.today)
    return p, audit, clock


def test_unapproved_is_logged_once_per_interval(tmp_path):
    p, audit, clock = policy(tmp_path)
    for _ in range(50):
        assert p.is_approved(STRANGER) is False
    assert len(audit.recent()) == 1
    clock.t += IGNORED_LOG_INTERVAL_S + 1
    p.is_approved(STRANGER)
    assert len(audit.recent()) == 2


def test_too_long_denied_with_reply(tmp_path):
    p, audit, _ = policy(tmp_path, max_message_chars=5)
    d = p.admit(OWNER, "x" * 6)
    assert not d.allowed and d.reason == "too_long" and d.reply
    assert audit.recent()[0]["detail"] == {"reason": "too_long", "user_id": OWNER}


def test_rate_limit_per_minute_then_recovers(tmp_path):
    p, _, clock = policy(tmp_path, rate_limit_per_minute=3)
    assert all(p.admit(OWNER, "hi").allowed for _ in range(3))
    assert p.admit(OWNER, "hi").reason == "rate_limited"
    clock.t += 61
    assert p.admit(OWNER, "hi").allowed


def test_daily_limit_resets_next_day(tmp_path):
    p, _, clock = policy(tmp_path, daily_request_limit=2, rate_limit_per_minute=100)
    assert p.admit(OWNER, "a").allowed and p.admit(OWNER, "b").allowed
    assert p.admit(OWNER, "c").reason == "daily_limit"
    clock.day += timedelta(days=1)
    assert p.admit(OWNER, "d").allowed


def test_denied_requests_do_not_consume_quota(tmp_path):
    p, _, _ = policy(tmp_path, daily_request_limit=1, max_message_chars=3)
    assert not p.admit(OWNER, "toolong").allowed
    assert p.admit(OWNER, "ok").allowed


def test_audit_redacts_secrets_and_truncates():
    a = AuditLog(None)
    a.record("model_error", error="bad nvapi-ABCDEFGHIJKLMNOP and " + "x" * 500)
    detail = a.recent()[0]["detail"]
    assert "nvapi-ABCDEF" not in detail["error"] and len(detail["error"]) <= 200


def test_audit_file_permissions_and_prune(tmp_path):
    path = tmp_path / "audit.sqlite"
    a = AuditLog(path)
    a.record("x")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert a.prune(retention_days=0) == 1
    assert a.recent() == []


async def test_bot_audits_events_but_never_message_text(tmp_path):
    bot, _, _ = make(tmp_path, "secret reply text")
    await bot.handle_update(msg(OWNER, text="my private question"))
    await bot.handle_update(msg(STRANGER, text="hello stranger text"))
    dump = json.dumps(bot.audit.recent(100))
    assert "my private question" not in dump
    assert "secret reply text" not in dump
    assert "hello stranger text" not in dump
    kinds = {e["kind"] for e in bot.audit.recent(100)}
    assert {"reply", "ignored_unapproved"} <= kinds
    reply = next(e for e in bot.audit.recent(100) if e["kind"] == "reply")
    assert reply["detail"]["chars_out"] == len("secret reply text")


async def test_bot_rate_limit_tells_user_once_per_message(tmp_path):
    bot, fake, _ = make(tmp_path, settings=Settings(rate_limit_per_minute=1))
    await bot.handle_update(msg(OWNER, text="one"))
    fake.calls.clear()
    await bot.handle_update(msg(OWNER, text="two"))
    assert "more requests than I can take" in fake.sent("sendMessage")[0]["text"]
    assert any(e["kind"] == "denied" for e in bot.audit.recent())


def test_audit_route_requires_token_and_returns_events(tmp_path):
    audit = AuditLog(None)
    audit.record("hello", n=1)
    c = TestClient(
        base_url="http://127.0.0.1:8787", app=create_app(Settings(), "t" * 40, None, audit=audit)
    )
    assert c.get("/v1/audit").status_code == 401
    r = c.get("/v1/audit", headers={"Authorization": "Bearer " + "t" * 40})
    assert r.json()["events"][0]["kind"] == "hello"


def test_approve_and_remove_are_audited(tmp_path):
    audit = AuditLog(None)
    allow = Allowlist(tmp_path / "a.json")
    c = TestClient(
        base_url="http://127.0.0.1:8787",
        app=create_app(Settings(), "t" * 40, None, allowlist=allow, audit=audit),
    )
    h = {"Authorization": "Bearer " + "t" * 40}
    c.post("/v1/telegram/allow", json={"user_id": 5}, headers=h)
    c.delete("/v1/telegram/allow/5", headers=h)
    assert [e["kind"] for e in audit.recent()] == ["removed", "approved"]
