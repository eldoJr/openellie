import os
from datetime import datetime, timedelta, timezone

import pytest

from openellie.config import Settings
from openellie.memory import Memory
from openellie.tools import ToolError, basic, default_registry, files, reminders
from openellie.tools.base import Confirm, Permission, ToolContext
from openellie.tools.files import ensure_workspace
from openellie.tools.reminders import MAX_PENDING_PER_USER, ReminderStore
from openellie.tools.schema import validate_args

TZ = timezone(timedelta(hours=2), "CEST")
NOW = datetime(2026, 12, 11, 10, 0, tzinfo=TZ)


def make_ctx(tmp_path, user_id=1, **overrides) -> ToolContext:
    base = {
        "user_id": user_id,
        "chat_id": user_id,
        "settings": Settings(),
        "memory": Memory(None),
        "reminders": ReminderStore(None),
        "workspace": ensure_workspace(tmp_path / "ws"),
        "fetcher": None,
        "now": lambda: NOW,
    }
    return ToolContext(**{**base, **overrides})


# ----- schema validation -----

SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "minLength": 1, "maxLength": 5},
        "n": {"type": "integer", "minimum": 1, "maximum": 10},
        "ratio": {"type": "number"},
        "flag": {"type": "boolean"},
        "mode": {"type": "string", "enum": ["a", "b"]},
    },
    "required": ["text"],
}


def test_valid_arguments_pass():
    args = {"text": "hi", "n": 3, "ratio": 0.5, "flag": True, "mode": "a"}
    assert validate_args(SCHEMA, args) == args


@pytest.mark.parametrize(
    "bad",
    [
        "not an object",
        {},
        {"text": "hi", "extra": 1},
        {"text": 5},
        {"text": ""},
        {"text": "toolong"},
        {"text": "a\x00b"},
        {"text": "hi", "n": "3"},
        {"text": "hi", "n": True},
        {"text": "hi", "n": 0},
        {"text": "hi", "n": 11},
        {"text": "hi", "ratio": "x"},
        {"text": "hi", "flag": 1},
        {"text": "hi", "mode": "c"},
    ],
)
def test_invalid_arguments_are_rejected(bad):
    with pytest.raises(ToolError):
        validate_args(SCHEMA, bad)


def test_every_registered_tool_has_a_valid_spec_and_sane_defaults():
    registry = default_registry(Settings())
    assert {"calculate", "set_reminder", "web_fetch", "write_file", "remember"} <= set(
        registry.names()
    )
    for spec in registry.specs():
        fn = spec["function"]
        assert spec["type"] == "function" and fn["name"] and fn["description"]
        assert fn["parameters"]["type"] == "object"
    # anything that changes state or leaves the machine is never "free"
    for name in registry.names():
        tool = registry.get(name)
        if tool.permission in (Permission.WRITE, Permission.EXEC, Permission.NETWORK):
            assert tool.confirm is not Confirm.NEVER, name
    assert registry.get("write_file").confirm is Confirm.ALWAYS
    assert registry.get("remember").confirm is Confirm.ALWAYS


def test_web_tool_can_be_switched_off():
    assert "web_fetch" not in default_registry(Settings(web_tools_enabled=False)).names()


# ----- calculator -----


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2+2", 4),
        ("(1250 * 0.2) + 14", 264.0),
        ("10/4", 2.5),
        ("7 // 2", 3),
        ("2 ** 10", 1024),
        ("-3 + 5", 2),
        ("sqrt(16)", 4.0),
        ("max(3, 9, 4)", 9),
        ("round(3.14159, 2)", 3.14),
        ("pi * 2", 6.283185307179586),
    ],
)
def test_calculator_results(expression, expected):
    assert basic.evaluate(expression) == pytest.approx(expected)


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('id')",
        "open('/etc/passwd')",
        "().__class__",
        "a + 1",
        "'x' * 5",
        "True + 1",
        "2 ** 100000",
        "9 ** 9 ** 9",
        "1 / 0",
        "1 +",
        "sqrt(-1)",
        "lambda: 1",
        "[1, 2][0]",
        "x" * 300,
        "max(a=1)",
    ],
)
def test_calculator_refuses_anything_but_arithmetic(expression):
    with pytest.raises(ToolError):
        basic.evaluate(expression)


async def test_calculate_and_time_tools(tmp_path):
    ctx = make_ctx(tmp_path)
    assert (await basic.CALCULATE.handler({"expression": "0.1 + 0.2"}, ctx)).text == "0.3"
    text = (await basic.GET_CURRENT_TIME.handler({}, ctx)).text
    assert "Friday 2026-12-11 10:00:00" in text and "CEST" in text


async def test_remember_saves_a_note_for_that_user_only(tmp_path):
    ctx = make_ctx(tmp_path, user_id=7)
    result = await basic.REMEMBER.handler({"text": "likes tea"}, ctx)
    assert "note 1" in result.text
    assert ctx.memory.notes(7) == ["likes tea"] and ctx.memory.notes(8) == []


# ----- reminders -----


async def test_reminder_with_delay(tmp_path):
    ctx = make_ctx(tmp_path)
    result = await reminders.SET_REMINDER.handler({"text": "call mum", "delay_minutes": 20}, ctx)
    assert "10:20" in result.text
    [item] = ctx.reminders.pending(1)
    assert item.text == "call mum" and item.due_ts == (NOW + timedelta(minutes=20)).timestamp()


async def test_reminder_at_a_local_time_and_validation(tmp_path):
    ctx = make_ctx(tmp_path)
    ok = await reminders.SET_REMINDER.handler({"text": "x", "at": "2026-12-12 09:00"}, ctx)
    assert "Sat 2026-12-12 09:00" in ok.text
    for args, message in [
        ({"text": "x"}, "exactly one"),
        ({"text": "x", "delay_minutes": 5, "at": "2026-12-12 09:00"}, "exactly one"),
        ({"text": "x", "at": "tomorrow"}, "YYYY-MM-DD"),
        ({"text": "x", "at": "2026-12-11 09:00"}, "already passed"),
        ({"text": "x", "at": "2028-01-01 09:00"}, "a year"),
    ]:
        with pytest.raises(ToolError, match=message):
            await reminders.SET_REMINDER.handler(args, ctx)


async def test_reminder_limit_list_and_cancel_are_per_user(tmp_path):
    ctx = make_ctx(tmp_path)
    for i in range(MAX_PENDING_PER_USER):
        await reminders.SET_REMINDER.handler({"text": f"r{i}", "delay_minutes": 5}, ctx)
    with pytest.raises(ToolError, match="pending reminders"):
        await reminders.SET_REMINDER.handler({"text": "one more", "delay_minutes": 5}, ctx)
    other = make_ctx(tmp_path, user_id=2, reminders=ctx.reminders)
    await reminders.SET_REMINDER.handler({"text": "mine", "delay_minutes": 5}, other)
    listing = (await reminders.LIST_REMINDERS.handler({}, other)).text
    assert listing.count("\n") == 0 and "mine" in listing and "r0" not in listing
    first = ctx.reminders.pending(1)[0].id
    with pytest.raises(ToolError):
        await reminders.CANCEL_REMINDER.handler({"id": first}, other)  # not theirs
    assert "Cancelled" in (await reminders.CANCEL_REMINDER.handler({"id": first}, ctx)).text


def test_store_due_sent_and_failure_flow(tmp_path):
    store = ReminderStore(tmp_path / "r.sqlite")
    assert (tmp_path / "r.sqlite").stat().st_mode & 0o777 == 0o600
    early = store.add(1, 1, 100.0, "early")
    store.add(1, 1, 9_999_999_999.0, "later")
    assert [r.id for r in store.due(200.0)] == [early]
    for _ in range(reminders.SEND_ATTEMPTS):
        store.record_failure(early)
    assert store.due(200.0) == []  # given up after repeated delivery failures
    again = store.add(1, 1, 100.0, "again")
    store.mark_sent(again)
    assert store.due(200.0) == []


# ----- workspace files -----


async def write(ctx, path, content="hello", mode=None):
    args = {"path": path, "content": content, **({"mode": mode} if mode else {})}
    return await files.WRITE_FILE.handler(args, ctx)


async def test_write_read_list_roundtrip(tmp_path):
    ctx = make_ctx(tmp_path)
    await write(ctx, "notes/todo.md", "buy milk")
    result = await files.READ_FILE.handler({"path": "notes/todo.md"}, ctx)
    assert result.text == "buy milk" and result.untrusted is True  # file text is outside data
    assert "todo.md" in (await files.LIST_FILES.handler({"folder": "notes"}, ctx)).text
    assert "notes/" in (await files.LIST_FILES.handler({}, ctx)).text
    assert (ctx.workspace / "notes" / "todo.md").stat().st_mode & 0o777 == 0o600


async def test_write_modes(tmp_path):
    ctx = make_ctx(tmp_path)
    await write(ctx, "a.txt", "one")
    with pytest.raises(ToolError, match="already exists"):
        await write(ctx, "a.txt", "two")
    await write(ctx, "a.txt", "two", mode="overwrite")
    await write(ctx, "a.txt", "+three", mode="append")
    assert (ctx.workspace / "a.txt").read_text() == "two+three"


@pytest.mark.parametrize(
    "path",
    ["../escape.txt", "/etc/passwd", "~/x.txt", "a/../../b.txt", "a\\b.txt", ".hidden.txt",
     "a/./b.txt", "a/b/c/d.txt", "bad\x00name.txt", "name with $.txt", ""],
)  # fmt: skip
async def test_paths_outside_the_workspace_are_refused(tmp_path, path):
    ctx = make_ctx(tmp_path)
    with pytest.raises(ToolError):
        await write(ctx, path)
    with pytest.raises(ToolError):
        await files.READ_FILE.handler({"path": path}, ctx)
    assert not (tmp_path / "escape.txt").exists()


async def test_symlinks_cannot_lead_out_of_the_workspace(tmp_path):
    ctx = make_ctx(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("top secret")
    os.symlink(outside, ctx.workspace / "link")
    os.symlink(outside / "secret.txt", ctx.workspace / "file.txt")
    for path in ("link/secret.txt", "file.txt"):
        with pytest.raises(ToolError, match="Links"):
            await files.READ_FILE.handler({"path": path}, ctx)
    with pytest.raises(ToolError, match="Links"):
        await write(ctx, "link/new.txt")
    with pytest.raises(ToolError, match="Links"):
        await write(ctx, "file.txt", "x", mode="overwrite")
    assert (outside / "secret.txt").read_text() == "top secret"
    assert "link" not in (await files.LIST_FILES.handler({}, ctx)).text  # links are hidden


async def test_only_plain_text_types_can_be_written(tmp_path):
    ctx = make_ctx(tmp_path)
    for name in ("run.sh", "x.py", "tool.exe", "noext", "a.js", "x.app"):
        with pytest.raises(ToolError, match="file types"):
            await write(ctx, name)


async def test_size_limits_and_binary_files(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    with pytest.raises(ToolError, match="too large"):
        await write(ctx, "big.txt", "x" * (files.MAX_FILE_BYTES + 1))
    monkeypatch.setattr(files, "MAX_WORKSPACE_BYTES", 20)
    await write(ctx, "a.txt", "x" * 15)
    with pytest.raises(ToolError, match="full"):
        await write(ctx, "b.txt", "y" * 15)
    (ctx.workspace / "bin.txt").write_bytes(b"ab\x00cd")
    with pytest.raises(ToolError, match="binary"):
        await files.READ_FILE.handler({"path": "bin.txt"}, ctx)


async def test_reading_missing_files_and_long_files(tmp_path):
    ctx = make_ctx(tmp_path, settings=Settings(max_tool_result_chars=10))
    with pytest.raises(ToolError, match="does not exist"):
        await files.READ_FILE.handler({"path": "nope.txt"}, ctx)
    (ctx.workspace / "long.txt").write_text("y" * 50)
    result = await files.READ_FILE.handler({"path": "long.txt"}, ctx)
    assert result.text.startswith("y" * 10) and "Cut off" in result.text


def test_workspace_folder_is_private(tmp_path):
    root = ensure_workspace(tmp_path / "w")
    assert root.stat().st_mode & 0o777 == 0o700


def test_write_approval_text_shows_what_will_happen(tmp_path):
    from openellie.agent import format_block

    args = {"path": "a.txt", "content": "hello world", "mode": "append"}
    text = files.WRITE_FILE.describe(args) + "\n" + format_block(files.WRITE_FILE.detail(args))
    assert (
        "Append" in text and "a.txt" in text and "11 characters" in text and "hello world" in text
    )


def test_array_arguments_are_checked_item_by_item():
    from openellie.tools.schema import validate_args

    schema = {
        "type": "object",
        "properties": {
            "to": {
                "type": "array",
                "items": {"type": "string", "maxLength": 5},
                "minItems": 1,
                "maxItems": 2,
            }
        },
    }
    assert validate_args(schema, {"to": ["a", "b"]}) == {"to": ["a", "b"]}
    for bad in ({"to": "a"}, {"to": []}, {"to": ["a", "b", "c"]}, {"to": ["toolong"]}, {"to": [1]}):
        with pytest.raises(ToolError):
            validate_args(schema, bad)
