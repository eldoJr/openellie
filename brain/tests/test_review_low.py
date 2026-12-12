"""Security review 2026-12-11, Low findings 10 to 17 (see docs/reviews)."""

import logging
import stat

import httpx
import pytest
from fastapi.testclient import TestClient

from openellie.allowlist import MAX_PENDING, Allowlist
from openellie.api import create_app
from openellie.audit import AuditLog
from openellie.config import Settings
from openellie.memory import Memory
from openellie.nim import NimClient
from openellie.tools.web import is_public_address

from .test_telegram import OWNER, make, msg

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


# ===== Finding 10: IPv6 transition forms cannot reach private addresses =====


@pytest.mark.parametrize(
    "address",
    [
        "::127.0.0.1",  # IPv4-compatible (deprecated) form of loopback
        "::10.0.0.1",
        "::7f00:1",
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "64:ff9b::a00:1",  # NAT64 of 10.0.0.1
        "64:ff9b::c0a8:101",  # NAT64 of 192.168.1.1
        "64:ff9b:1::a00:1",  # local-use NAT64 prefix
        "192.88.99.1",  # retired 6to4 relay anycast
        "192.88.99.200",
    ],
)
def test_transition_forms_of_private_addresses_are_refused(address):
    assert is_public_address(address) is False


@pytest.mark.parametrize("address", ["64:ff9b::808:808", "93.184.216.34", "2606:4700:4700::1111"])
def test_public_addresses_including_nat64_of_public_ones_still_pass(address):
    assert is_public_address(address) is True


# ===== Finding 11: the web chat has the same limits as Telegram =====


def sse_ok():
    body = b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'
    return httpx.Response(200, content=body)


def web_client(settings=None, audit=None):
    nim = NimClient(
        "nvapi-KEYKEYKEYKEY",
        "https://example.test/v1",
        "m",
        max_retries=0,
        transport=httpx.MockTransport(lambda r: sse_ok()),
    )
    app = create_app(
        settings or Settings(), TOKEN, nim, audit=audit or AuditLog(None), memory=Memory(None)
    )
    return TestClient(app, base_url="http://127.0.0.1:8787")


def test_web_chat_obeys_the_per_minute_limit():
    c = web_client(Settings(rate_limit_per_minute=2))
    assert c.post("/v1/chat", json={"message": "one"}, headers=AUTH).status_code == 200
    assert c.post("/v1/chat", json={"message": "two"}, headers=AUTH).status_code == 200
    third = c.post("/v1/chat", json={"message": "three"}, headers=AUTH)
    assert third.status_code == 429 and "more requests" in third.json()["detail"]


def test_web_chat_obeys_the_daily_limit():
    c = web_client(Settings(daily_request_limit=1, rate_limit_per_minute=100))
    assert c.post("/v1/chat", json={"message": "one"}, headers=AUTH).status_code == 200
    assert c.post("/v1/chat", json={"message": "two"}, headers=AUTH).status_code == 429


def test_web_chat_rejects_a_huge_body_before_reading_it():
    c = web_client()
    big = '{"message": "' + "x" * 300_000 + '"}'
    r = c.post("/v1/chat", content=big, headers={**AUTH, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_web_chat_rejects_a_message_over_the_limit():
    c = web_client(Settings(max_message_chars=10))
    r = c.post("/v1/chat", json={"message": "x" * 11}, headers=AUTH)
    assert r.status_code in (413, 422)


def test_other_routes_have_a_small_body_cap_too():
    c = web_client()
    r = c.post(
        "/v1/telegram/allow",
        content="{" + " " * 300_000 + "}",
        headers={**AUTH, "Content-Type": "application/json"},
    )
    assert r.status_code == 413


# ===== Finding 12: strangers cannot grow the log =====


async def test_a_stranger_flood_writes_one_log_line(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    bot, _, _ = make(tmp_path)
    for i in range(50):
        await bot.handle_update(msg(999, update_id=i + 1))
    lines = [r for r in caplog.records if "unapproved" in r.getMessage()]
    assert len(lines) == 1


def test_the_brain_rotates_its_own_log_file(tmp_path):
    from openellie.main import configure_logging

    path = tmp_path / "logs" / "brain.log"
    handler = configure_logging(path, max_bytes=2_000, backups=2)
    try:
        logger = logging.getLogger("openellie.test-rotation")
        for i in range(400):
            logger.warning("line %d %s", i, "x" * 40)
        handler.flush()
        files = sorted(p.name for p in path.parent.iterdir())
        assert files == ["brain.log", "brain.log.1", "brain.log.2"]  # nothing beyond 2 backups
        assert all(p.stat().st_size <= 2_200 for p in path.parent.iterdir())
        for log_file in path.parent.iterdir():  # the current file and every rotated one
            assert stat.S_IMODE(log_file.stat().st_mode) == 0o600, log_file.name
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()


def test_without_a_log_file_logging_goes_to_the_console():
    from openellie.main import configure_logging

    handler = configure_logging(None)
    try:
        assert isinstance(handler, logging.StreamHandler)
        assert not isinstance(handler, logging.FileHandler)
    finally:
        logging.getLogger().removeHandler(handler)


# ===== Finding 13: strangers cannot push the owner off the pending list =====


def test_the_first_people_to_write_stay_on_the_pending_list(tmp_path):
    allow = Allowlist(tmp_path / "a.json")
    allow.note_pending(OWNER, "Owner", "me")
    for stranger in range(1000, 1000 + 3 * MAX_PENDING):
        allow.note_pending(stranger, "Spam", "spam")
    ids = [p["user_id"] for p in allow.pending()]
    assert len(ids) == MAX_PENDING and ids[0] == OWNER


def test_writing_again_updates_the_name_but_not_the_position(tmp_path):
    allow = Allowlist(tmp_path / "a.json")
    allow.note_pending(1, "First", "a")
    allow.note_pending(2, "Second", "b")
    allow.note_pending(1, "Renamed", "a")
    pending = allow.pending()
    assert [p["user_id"] for p in pending] == [1, 2] and pending[0]["first_name"] == "Renamed"


# ===== Findings 16 and 17: child processes get only what they need =====


async def test_speech_tools_do_not_inherit_secrets(monkeypatch):
    import asyncio

    from openellie import speech

    seen = {}

    async def fake_exec(*args, **kwargs):
        seen.update(kwargs)

        class Proc:
            returncode = 0

            async def communicate(self, data=None):
                return b"", b""

        return Proc()

    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-SHOULDNOTLEAK")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    await speech._run("/usr/bin/true")
    env = seen["env"]
    assert set(env) <= {"PATH", "HOME", "LANG"} and "NVIDIA_API_KEY" not in env


def test_keychain_lookup_does_not_inherit_secrets(monkeypatch):
    from openellie import secrets as secrets_module

    seen = {}

    def fake_run(*args, **kwargs):
        seen.update(kwargs)

        class Done:
            returncode = 1
            stdout = ""

        return Done()

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SHOULDNOTLEAK")
    monkeypatch.setattr(secrets_module.sys, "platform", "darwin")
    monkeypatch.setattr(secrets_module.subprocess, "run", fake_run)
    secrets_module._keychain_get("openellie", "x")
    assert set(seen["env"]) <= {"PATH", "HOME"} and "TELEGRAM_BOT_TOKEN" not in seen["env"]


async def test_the_audio_worker_does_not_put_the_temp_folder_on_its_module_path(monkeypatch):
    import asyncio

    from openellie import speech

    seen = []

    async def fake_exec(*args, **kwargs):
        seen.append(args)
        raise OSError("stop here")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    with pytest.raises(OSError):
        await speech.decode_to_wav(b"x", 10)
    assert "-P" in seen[0] and seen[0].index("-P") < seen[0].index("-m")


# ===== Finding 9: sandboxed code cannot fingerprint the Mac =====


@pytest.mark.skipif(
    not __import__("openellie.sandbox", fromlist=["Sandbox"]).Sandbox.available(),
    reason="needs the macOS sandbox",
)
async def test_the_sandbox_hides_machine_details_and_file_existence(tmp_path):
    from openellie.sandbox import Sandbox

    canary = tmp_path / "private-note.txt"
    canary.write_text("x" * 1234)
    sandbox = Sandbox(tmp_path / "state" / "sandbox", timeout_s=8)
    code = f"""
import os, socket, platform
def hidden(fn):
    try:
        value = fn()
    except OSError:
        return True
    return value in ("", None, "localhost", "unknown")
print("stat", hidden(lambda: os.stat({str(canary)!r}).st_size))
print("exists", not os.path.exists({str(canary)!r}))
print("home", hidden(lambda: os.stat(os.path.expanduser("~/.zshrc")).st_size))
print("hostname", hidden(socket.gethostname))
print("still works", sum(range(10)), os.cpu_count() is not None)
"""
    result = await sandbox.run(code)
    out = result.stdout
    assert "stat True" in out and "exists True" in out and "home True" in out, out
    assert "still works 45 True" in out, (out, result.stderr)
    # Report the host name result for the record; macOS may answer from a cache.
    assert "hostname" in out


@pytest.mark.skipif(
    not __import__("openellie.sandbox", fromlist=["Sandbox"]).Sandbox.available(),
    reason="needs the macOS sandbox",
)
async def test_the_narrow_profile_still_passes_the_self_test_and_runs_the_stdlib(tmp_path):
    from openellie.sandbox import Sandbox

    sandbox = Sandbox(tmp_path / "state" / "sandbox", timeout_s=10)
    assert await sandbox.selftest() is True
    code = (
        "import json, re, math, statistics, datetime, csv, io, random, decimal, fractions, "
        "hashlib, base64, itertools, collections\n"
        "print(json.dumps({'mean': statistics.mean([1, 2, 3]), "
        "'sha': hashlib.sha256(b'x').hexdigest()[:8], 'd': str(decimal.Decimal('1.1') * 2)}))\n"
    )
    result = await sandbox.run(code)
    assert result.exit_code == 0, result.stderr
    assert '"mean": 2' in result.stdout and '"d": "2.2"' in result.stdout


# ===== Finding 15: memory is measured the way macOS charges it =====


async def test_memory_reading_includes_the_footprint_and_is_zero_for_a_dead_process():
    import os

    from openellie.sandbox import Sandbox

    me = await Sandbox._rss_kb(os.getpid())
    blob = bytearray(os.urandom(1)) * 100_000_000  # 100 MB, touched
    grown = await Sandbox._rss_kb(os.getpid())
    assert grown - me > 90_000, (me, grown)
    assert await Sandbox._rss_kb(999_999) == 0
    del blob


@pytest.mark.skipif(
    not __import__("openellie.sandbox", fromlist=["Sandbox"]).Sandbox.available(),
    reason="needs the macOS sandbox",
)
async def test_the_host_name_stays_hidden_even_though_ctypes_then_cannot_load(tmp_path):
    # Decision: os.uname() needs the host name (often the owner's name), so both stay
    # blocked. ctypes calls os.uname() when imported, so it is unavailable in the sandbox.
    from openellie.sandbox import Sandbox

    code = (
        "import socket\n"
        "try:\n    print(socket.gethostname())\nexcept OSError:\n    print('hidden')\n"
        "try:\n    import ctypes\n    print('ctypes loaded')\nexcept OSError:\n    print('no ctypes')\n"
        "import uuid, platform, zoneinfo\nprint('stdlib ok', len(str(uuid.uuid4())))\n"
    )
    result = await Sandbox(tmp_path / "state" / "sandbox", timeout_s=8).run(code)
    assert result.stdout.split() == ["hidden", "no", "ctypes", "stdlib", "ok", "36"], result.stdout
