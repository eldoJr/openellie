"""Tools with no side effects: the current time, a calculator, and remembering a note."""

from __future__ import annotations

import ast
import math
import operator
from typing import Any

from ..memory import NoteError
from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

# ----- current time -----


async def _current_time(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    now = ctx.now()
    return ToolResult(f"{now:%A %Y-%m-%d %H:%M:%S} ({now.tzname()}, UTC{now:%z})")


GET_CURRENT_TIME = Tool(
    name="get_current_time",
    description="Get the current local date and time.",
    parameters={"type": "object", "properties": {}},
    permission=Permission.READ,
    confirm=Confirm.NEVER,
    handler=_current_time,
    describe=lambda a: "Check the current time",
)

# ----- calculator -----

MAX_EXPRESSION_CHARS = 200
MAX_EXPONENT = 1000
MAX_DIGITS = 1000

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCTIONS = {
    "sqrt": math.sqrt,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "floor": math.floor,
    "ceil": math.ceil,
    "log": math.log,
    "log10": math.log10,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
}
_CONSTANTS = {"pi": math.pi, "e": math.e}


def evaluate(expression: str) -> float | int:
    """Evaluate arithmetic safely. No names, attributes, calls to anything but the list above."""
    if len(expression) > MAX_EXPRESSION_CHARS:
        raise ToolError("That expression is too long.")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError:
        raise ToolError("I could not read that expression.") from None
    try:
        value = _eval(tree.body)
    except (ZeroDivisionError, OverflowError, ValueError):
        raise ToolError("That calculation is not possible.") from None
    if isinstance(value, int) and len(str(abs(value))) > MAX_DIGITS:
        raise ToolError("The result is too large.")
    return value


def _eval(node: ast.AST) -> float | int:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        if isinstance(node.value, bool):
            raise ToolError("Only numbers are allowed.")
        return node.value
    if isinstance(node, ast.Name) and node.id in _CONSTANTS:
        return _CONSTANTS[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise ToolError("That exponent is too large.")
        return _BINARY[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _FUNCTIONS
        and not node.keywords
        and len(node.args) <= 4
    ):
        return _FUNCTIONS[node.func.id](*[_eval(a) for a in node.args])
    raise ToolError("Only plain arithmetic is allowed.")


async def _calculate(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    value = evaluate(args["expression"])
    if isinstance(value, float):
        value = round(value, 12)
    return ToolResult(str(value))


CALCULATE = Tool(
    name="calculate",
    description=(
        "Evaluate an arithmetic expression exactly, for example '(1250 * 0.2) + 14'. "
        "Supports + - * / // % **, parentheses, sqrt, abs, round, min, max, floor, ceil, "
        "log, log10, sin, cos, tan, pi and e. Use it instead of doing sums by hand."
    ),
    parameters={
        "type": "object",
        "properties": {"expression": {"type": "string", "maxLength": MAX_EXPRESSION_CHARS}},
        "required": ["expression"],
    },
    permission=Permission.READ,
    confirm=Confirm.NEVER,
    handler=_calculate,
    describe=lambda a: f"Calculate {a.get('expression', '')}"[:200],
)

# ----- remember a note -----


async def _remember(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        number = ctx.memory.add_note(ctx.user_id, args["text"])
    except NoteError as exc:
        raise ToolError(str(exc)) from None
    return ToolResult(f"Saved as note {number}.")


REMEMBER = Tool(
    name="remember",
    description=(
        "Save a short note about the user to long-term memory, such as a preference or a fact "
        "they told you. Only use it when the user asks you to remember something."
    ),
    parameters={
        "type": "object",
        "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 300}},
        "required": ["text"],
    },
    permission=Permission.WRITE,
    confirm=Confirm.ALWAYS,  # long-term memory shapes every later answer, so always ask
    handler=_remember,
    describe=lambda a: f"Save this note to your memory: {a.get('text', '')}"[:300],
)
