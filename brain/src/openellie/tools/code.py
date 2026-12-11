"""run_python: run a short Python program in the sandbox (see ../sandbox.py).

The user is shown the full code before it runs, and what they see must be exactly what
runs. So the code may contain only plain printable characters and newlines. Invisible and
look-alike control characters (for example right-to-left overrides) could make the code on
screen differ from the code that executes, so such code is refused.
"""

from __future__ import annotations

from typing import Any

from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

MAX_CODE_CHARS = 3000
MAX_LINES = 120


def validate_code(code: str) -> str:
    if not code.strip():
        raise ToolError("There is no code to run.")
    if len(code) > MAX_CODE_CHARS or code.count("\n") + 1 > MAX_LINES:
        raise ToolError("That program is too long. Keep it short and print only what is needed.")
    for ch in code:
        if ch != "\n" and not ch.isprintable():
            raise ToolError(
                "The code contains tabs, control or invisible characters. Use plain spaces."
            )
    return code


def _describe_status(result) -> str:
    if result.killed == "timeout":
        return f"The program was stopped after {result.seconds:g} seconds (time limit)."
    if result.killed == "memory":
        return "The program was stopped because it used too much memory."
    if result.killed == "output":
        return "The program was stopped because it printed far too much."
    if result.killed == "disk":
        return "The program was stopped because it wrote too much to disk."
    return f"exit code: {result.exit_code}"


async def _run_python(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    if ctx.sandbox is None:
        raise ToolError("Running code is not available on this machine.")
    code = validate_code(args["code"])
    result = await ctx.sandbox.run(code)
    status = _describe_status(result)
    parts = [status]
    if result.stdout:
        parts.append(f"--- stdout ---\n{result.stdout.rstrip()}")
    if result.stderr:
        parts.append(f"--- stderr ---\n{result.stderr.rstrip()}")
    if not result.stdout and not result.stderr and result.killed is None:
        parts.append("(no output. Use print() to show a result.)")
    if result.truncated:
        parts.append("[Output was cut off.]")
    return ToolResult(
        "\n".join(parts),
        audit={
            "exit_code": -1 if result.exit_code is None else result.exit_code,
            "killed": result.killed or "",
            "seconds": result.seconds,
            "out_chars": len(result.stdout) + len(result.stderr),
        },
    )


def make_run_python(confirm: Confirm = Confirm.ALWAYS) -> Tool:
    return Tool(
        name="run_python",
        description=(
            "Run a short Python 3 program in a locked-down sandbox and get its printed output. "
            "The sandbox has no network, cannot see any of the user's files, and has only the "
            "standard library (no pip packages, and no ctypes or sqlite3). It stops after about 10 seconds. Use it for "
            "calculations, data wrangling, parsing text or JSON, dates, and checking logic that "
            "is hard to do by hand. Show results with print(). Use plain spaces, not tabs."
        ),
        parameters={
            "type": "object",
            "properties": {"code": {"type": "string", "minLength": 1, "maxLength": MAX_CODE_CHARS}},
            "required": ["code"],
        },
        permission=Permission.EXEC,
        confirm=confirm,
        handler=_run_python,
        describe=lambda a: (
            "Run this Python program in the sandbox (no network, no access to your files):"
        ),
        detail=lambda a: str(a.get("code", "")),
        check=lambda a: validate_code(a["code"]),
        timeout_s=30.0,
    )
