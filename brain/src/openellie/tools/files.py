"""A private workspace folder Ellie can read and write: ~/.openellie/workspace.

Ellie cannot touch anything outside it. Paths are checked twice: by shape (plain names, no
"..", no absolute paths, no links) and by where they resolve to. Files are opened without
following links. Only plain-text file types may be written, size is capped, and writing
always needs the user's approval.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

WRITE_EXTENSIONS = {
    ".txt", ".md", ".csv", ".json", ".log", ".yaml", ".yml", ".toml", ".ini", ".xml", ".html",
    ".css",
}  # fmt: skip
MAX_FILE_BYTES = 200_000
MAX_WORKSPACE_BYTES = 20_000_000
MAX_DEPTH = 3
MAX_WRITE_CHARS = 3000
MAX_LISTED = 100
COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,63}")


def ensure_workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    return root


def resolve_in_workspace(root: Path, relative: str, *, allow_empty: bool = False) -> Path:
    """Turn a model-supplied relative path into a safe absolute one, or raise ToolError."""
    if relative.strip() == "" and allow_empty:
        return root
    if not relative or "\\" in relative or relative.startswith(("/", "~")):
        raise ToolError("Use a plain relative path such as notes/todo.md.")
    parts = relative.split("/")
    if len(parts) > MAX_DEPTH:
        raise ToolError(f"Paths can be at most {MAX_DEPTH} levels deep.")
    for part in parts:
        if part in (".", "..") or not COMPONENT.fullmatch(part):
            raise ToolError("That file name has characters that are not allowed.")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ToolError("Links are not allowed in the workspace.")
    if not current.resolve(strict=False).is_relative_to(root.resolve()):
        raise ToolError("That path is outside the workspace.")
    return current


def _workspace_size(root: Path) -> int:
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink())


def _read_bytes(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise ToolError("That file does not exist.") from None
    except OSError:
        raise ToolError("I could not open that file.") from None
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ToolError("That file is too large to read.")
    return data


async def _list_files(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    folder = resolve_in_workspace(ctx.workspace, args.get("folder", ""), allow_empty=True)
    if not folder.is_dir():
        raise ToolError("That folder does not exist.")
    lines = []
    for entry in sorted(folder.iterdir())[:MAX_LISTED]:
        if entry.is_symlink():
            continue
        suffix = "/" if entry.is_dir() else f"  ({entry.stat().st_size} bytes)"
        lines.append(f"{entry.name}{suffix}")
    return ToolResult("\n".join(lines) if lines else "The folder is empty.")


LIST_FILES = Tool(
    name="list_files",
    description="List the files in Ellie's private workspace folder (or a folder inside it).",
    parameters={
        "type": "object",
        "properties": {"folder": {"type": "string", "maxLength": 200}},
    },
    permission=Permission.READ,
    confirm=Confirm.NEVER,
    handler=_list_files,
    describe=lambda a: f"List files in {a.get('folder') or 'the workspace'}",
)


async def _read_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = resolve_in_workspace(ctx.workspace, args["path"])
    data = _read_bytes(path)
    if b"\x00" in data:
        raise ToolError("That file looks binary, so I cannot read it as text.")
    text = data.decode("utf-8", errors="replace")
    limit = ctx.settings.max_tool_result_chars
    if len(text) > limit:
        text = text[:limit] + "\n[Cut off here.]"
    # Files may hold text copied from the web, so treat the contents as outside data.
    return ToolResult(text, untrusted=True, audit={"bytes": len(data)})


READ_FILE = Tool(
    name="read_file",
    description="Read a text file from Ellie's private workspace folder.",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 200}},
        "required": ["path"],
    },
    permission=Permission.READ,
    confirm=Confirm.NEVER,
    handler=_read_file,
    describe=lambda a: f"Read the file {a.get('path', '')}",
)


async def _write_file(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = resolve_in_workspace(ctx.workspace, args["path"])
    if path.suffix.lower() not in WRITE_EXTENSIONS:
        raise ToolError(
            f"I can only write these file types: {', '.join(sorted(WRITE_EXTENSIONS))}."
        )
    data = args["content"].encode("utf-8")
    mode = args.get("mode", "create")
    existing = path.stat().st_size if path.exists() and path.is_file() else 0
    new_size = existing + len(data) if mode == "append" else len(data)
    if new_size > MAX_FILE_BYTES:
        raise ToolError("That file would be too large.")
    if (
        _workspace_size(ctx.workspace) - (0 if mode == "append" else existing) + len(data)
        > MAX_WORKSPACE_BYTES
    ):
        raise ToolError("The workspace is full.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW
    flags |= {"create": os.O_EXCL, "overwrite": os.O_TRUNC, "append": os.O_APPEND}[mode]
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        raise ToolError("That file already exists. Use mode overwrite or append.") from None
    except OSError:
        raise ToolError("I could not write that file.") from None
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return ToolResult(
        f"Wrote {len(data)} bytes to {args['path']} ({mode}).", audit={"bytes": len(data)}
    )


WRITE_FILE = Tool(
    name="write_file",
    description=(
        "Write a plain-text file in Ellie's private workspace folder (notes, lists, drafts). "
        "mode 'create' fails if the file exists, 'overwrite' replaces it, 'append' adds to it. "
        "Each call can write up to 3000 characters; write longer files in parts with append."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 200},
            # Small enough that the whole content fits in the approval message.
            "content": {"type": "string", "maxLength": MAX_WRITE_CHARS},
            "mode": {"type": "string", "enum": ["create", "overwrite", "append"]},
        },
        "required": ["path", "content"],
    },
    permission=Permission.WRITE,
    confirm=Confirm.ALWAYS,
    handler=_write_file,
    describe=lambda a: f"{a.get('mode', 'create').capitalize()} the file {a.get('path', '')} with:",
    detail=lambda a: str(a.get("content", "")),
)
