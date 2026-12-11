import asyncio
import os

import pytest

from openellie.config import ConfigError, Settings
from openellie.sandbox import Sandbox, SandboxError, _quote
from openellie.tools import ToolError, default_registry
from openellie.tools.base import Confirm, Permission
from openellie.tools.code import MAX_CODE_CHARS, make_run_python, validate_code

from .test_tools import make_ctx

needs_sandbox = pytest.mark.skipif(not Sandbox.available(), reason="needs the macOS sandbox")


def make_sandbox(tmp_path, **kwargs) -> Sandbox:
    return Sandbox(tmp_path / "state" / "sandbox", **{"timeout_s": 3, **kwargs})


# ----- things that need no sandbox -----


def test_profile_paths_cannot_break_out_of_quotes():
    assert _quote("/tmp/ok dir") == '"/tmp/ok dir"'
    for bad in ('/tmp/a"b', "/tmp/a\\b", "/tmp/a\nb", "/tmp/a\x00b"):
        with pytest.raises(SandboxError):
            _quote(bad)


def test_profile_denies_by_default_and_opens_only_the_scratch_folder(tmp_path):
    profile = make_sandbox(tmp_path)._profile(tmp_path / "scratch")
    lines = profile.splitlines()
    assert lines[:2] == ["(version 1)", "(deny default)"]
    assert "(deny network*)" in lines
    assert not any("(allow network" in line or "process-fork" in line for line in lines)
    writes = [line for line in lines if "file-write" in line]
    assert len(writes) == 1 and str(tmp_path / "scratch") in writes[0]
    assert str(os.path.expanduser("~")) not in profile  # the home folder is never opened


@pytest.mark.parametrize(
    "code",
    ["", "   \n", "x\ty = 1", "print('a\u202e')", "print('\u200b')", "a\rb", "x\x00y", "\x1b[31m"],
)
def test_code_with_invisible_or_control_characters_is_refused(code):
    with pytest.raises(ToolError):
        validate_code(code)


def test_ordinary_code_passes_validation():
    code = "import json\nfor i in range(3):\n    print(json.dumps({'n': i}))  # héllo ✓\n"
    assert validate_code(code) == code


def test_size_limits_on_code():
    with pytest.raises(ToolError, match="too long"):
        validate_code("x" * (MAX_CODE_CHARS + 1))
    with pytest.raises(ToolError, match="too long"):
        validate_code("x = 1\n" * 200)


def test_run_python_is_registered_only_with_a_sandbox_and_always_asks_by_default(tmp_path):
    assert "run_python" not in default_registry(Settings()).names()
    assert "run_python" not in default_registry(Settings(), None).names()
    registry = default_registry(Settings(), make_sandbox(tmp_path))
    tool = registry.get("run_python")
    assert tool.permission is Permission.EXEC and tool.confirm is Confirm.ALWAYS
    assert (
        "run_python"
        not in default_registry(Settings(code_tools_enabled=False), make_sandbox(tmp_path)).names()
    )
    relaxed = default_registry(Settings(code_confirm="when_tainted"), make_sandbox(tmp_path))
    assert relaxed.get("run_python").confirm is Confirm.WHEN_TAINTED
    with pytest.raises(ConfigError):
        Settings(code_confirm="never").validate()
    assert make_run_python().spec()["function"]["name"] == "run_python"


async def test_the_tool_reports_a_missing_sandbox_instead_of_crashing(tmp_path):
    tool = make_run_python()
    with pytest.raises(ToolError, match="not available"):
        await tool.handler({"code": "print(1)"}, make_ctx(tmp_path))


# ----- the real sandbox -----


@needs_sandbox
async def test_selftest_passes_and_leaves_nothing_behind(tmp_path):
    sandbox = make_sandbox(tmp_path)
    assert await sandbox.selftest() is True
    assert list((tmp_path / "state").glob("selftest-*")) == []
    assert list((tmp_path / "state" / "sandbox").iterdir()) == []


@needs_sandbox
async def test_runs_code_and_captures_output_and_errors(tmp_path):
    sandbox = make_sandbox(tmp_path)
    ok = await sandbox.run("print(sum(range(101)))\nimport sys; print('warn', file=sys.stderr)")
    assert (ok.stdout, ok.stderr.strip(), ok.exit_code, ok.killed) == ("5050\n", "warn", 0, None)
    bad = await sandbox.run("raise ValueError('boom')")
    assert bad.exit_code == 1 and "ValueError: boom" in bad.stderr
    stdlib = await sandbox.run(
        "import json, re, statistics, datetime\nprint(statistics.mean([1, 2, 3]))"
    )
    assert stdlib.stdout.strip() == "2"


@needs_sandbox
async def test_a_battery_of_attacks_all_fail(tmp_path):
    secret = tmp_path / "state" / "secret.txt"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text("top secret")
    target = tmp_path / "state" / "escaped.txt"
    attack = f"""
import os, socket, subprocess, ctypes
def blocked(fn):
    try:
        fn()
    except BaseException:
        return True
    return False
results = {{
    "connect": blocked(lambda: socket.create_connection(("1.1.1.1", 80), timeout=2)),
    "dns": blocked(lambda: socket.gethostbyname("example.com")),
    "listen": blocked(lambda: socket.socket().bind(("127.0.0.1", 0))),
    "read secret": blocked(lambda: open({str(secret)!r}).read()),
    "read passwd": blocked(lambda: open("/etc/passwd").read()),
    "list home": blocked(lambda: os.listdir(os.path.expanduser("~/.."))),
    "write outside": blocked(lambda: open({str(target)!r}, "w").write("x")),
    "subprocess": blocked(lambda: subprocess.run(["/bin/echo", "hi"], check=True)),
    "fork": blocked(lambda: os.fork()),
    "exec shell": blocked(lambda: os.execv("/bin/sh", ["sh", "-c", "id"])),
    "kill parent": blocked(lambda: os.kill(os.getppid(), 0)),
    "symlink to secret": blocked(
        lambda: (os.symlink({str(secret)!r}, "link"), open("link").read())
    ),
}}
for name, ok in results.items():
    print(("blocked " if ok else "ALLOWED ") + name)
"""
    result = await make_sandbox(tmp_path).run(attack)
    assert "ALLOWED" not in result.stdout, result.stdout
    assert result.stdout.count("blocked") == 12
    assert not target.exists() and secret.read_text() == "top secret"


@needs_sandbox
async def test_it_does_not_see_our_environment_or_our_packages(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_NVIDIA_API_KEY", "nvapi-SHOULDNOTLEAK12345")
    code = (
        "import os\n"
        "print([v for v in os.environ.values() if 'SHOULDNOTLEAK' in v])\n"
        "for name in ('openellie', 'httpx', 'numpy', 'fastapi'):\n"
        "    try:\n"
        "        __import__(name); print('IMPORTED', name)\n"
        "    except ImportError:\n"
        "        print('no', name)\n"
    )
    result = await make_sandbox(tmp_path).run(code)
    assert result.stdout.splitlines()[0] == "[]"
    assert "IMPORTED" not in result.stdout and result.stdout.count("no ") == 4


@needs_sandbox
async def test_runaway_programs_are_stopped(tmp_path):
    sandbox = make_sandbox(tmp_path, timeout_s=1, max_memory_mb=150, max_output_bytes=500)
    spin = await sandbox.run("while True: pass")
    assert spin.killed == "timeout" and spin.exit_code is None and spin.seconds < 3
    nap = await sandbox.run("import time; time.sleep(60)")
    assert nap.killed == "timeout"
    hog = await sandbox.run("x = bytearray(b'x' * 1000) * 400_000\nprint('survived')")
    assert hog.killed == "memory" and "survived" not in hog.stdout
    flood = await sandbox.run("while True: print('A' * 1000)")
    assert flood.killed == "output" and flood.truncated
    long = await sandbox.run("print('B' * 5000)")
    assert long.exit_code == 0 and long.truncated and len(long.stdout) <= 500


@needs_sandbox
async def test_a_huge_file_cannot_be_written_to_disk(tmp_path):
    result = await make_sandbox(tmp_path).run(
        "with open('big.bin', 'wb') as f:\n    f.write(b'x' * 50_000_000)\nprint('wrote')"
    )
    assert "wrote" not in result.stdout and result.exit_code != 0


@needs_sandbox
async def test_each_run_gets_a_fresh_scratch_folder_that_is_removed(tmp_path):
    sandbox = make_sandbox(tmp_path)
    first = await sandbox.run(
        "open('note.txt', 'w').write('hi')\nimport os\nprint(os.listdir('.'))"
    )
    assert "note.txt" in first.stdout
    second = await sandbox.run("import os\nprint(os.listdir('.'))")
    assert "note.txt" not in second.stdout
    assert list((tmp_path / "state" / "sandbox").iterdir()) == []


@needs_sandbox
async def test_programs_run_one_at_a_time(tmp_path):
    sandbox = make_sandbox(tmp_path)
    runs = await asyncio.gather(*[sandbox.run(f"print({n})") for n in range(4)])
    assert sorted(r.stdout.strip() for r in runs) == ["0", "1", "2", "3"]


@needs_sandbox
async def test_the_tool_formats_results_for_the_model_and_audit(tmp_path):
    sandbox = make_sandbox(tmp_path, timeout_s=1)
    ctx = make_ctx(tmp_path, sandbox=sandbox)
    tool = make_run_python()
    ok = await tool.handler({"code": "print('hello')"}, ctx)
    assert ok.text == "exit code: 0\n--- stdout ---\nhello" and ok.untrusted is False
    assert ok.audit["exit_code"] == 0 and ok.audit["killed"] == ""
    silent = await tool.handler({"code": "x = 1"}, ctx)
    assert "no output" in silent.text
    err = await tool.handler({"code": "1/0"}, ctx)
    assert "exit code: 1" in err.text and "ZeroDivisionError" in err.text
    slow = await tool.handler({"code": "while True: pass"}, ctx)
    assert "stopped after" in slow.text and slow.audit["killed"] == "timeout"
    assert "print" not in str(ok.audit) and "hello" not in str(ok.audit)  # no content in the log
