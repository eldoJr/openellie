"""Small JSON-schema checker for tool arguments.

The model writes tool arguments as text, so they are untrusted input. Supported: an object
with typed properties (string, integer, number, boolean, and arrays of those), `required`,
`enum`, string length, numeric range and array size limits. Unknown properties are rejected.
"""

from __future__ import annotations

from typing import Any

from .base import ToolError


def validate_args(schema: dict[str, Any], args: Any) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ToolError("Arguments must be a JSON object.")
    properties: dict[str, dict[str, Any]] = schema.get("properties", {})
    unknown = sorted(set(args) - set(properties))
    if unknown:
        raise ToolError(f"Unknown argument: {unknown[0]!r}.")
    for name in schema.get("required", []):
        if name not in args:
            raise ToolError(f"Missing argument: {name!r}.")
    for name, value in args.items():
        _check(name, properties[name], value)
    return args


def _check(name: str, spec: dict[str, Any], value: Any) -> None:
    kind = spec.get("type")
    if kind == "string":
        if not isinstance(value, str):
            raise ToolError(f"Argument {name!r} must be a string.")
        if len(value) > spec.get("maxLength", 10_000):
            raise ToolError(f"Argument {name!r} is too long.")
        if len(value) < spec.get("minLength", 0):
            raise ToolError(f"Argument {name!r} is too short.")
        if "\x00" in value:
            raise ToolError(f"Argument {name!r} contains an invalid character.")
    elif kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ToolError(f"Argument {name!r} must be an integer.")
        _check_range(name, spec, value)
    elif kind == "number":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ToolError(f"Argument {name!r} must be a number.")
        _check_range(name, spec, value)
    elif kind == "array":
        if not isinstance(value, list):
            raise ToolError(f"Argument {name!r} must be a list.")
        if len(value) > spec.get("maxItems", 20):
            raise ToolError(f"Argument {name!r} has too many items.")
        if len(value) < spec.get("minItems", 0):
            raise ToolError(f"Argument {name!r} needs at least {spec['minItems']} item(s).")
        item = spec.get("items", {})
        if item.get("type") == "array":
            raise ToolError(f"Argument {name!r} has an unsupported type.")
        for index, element in enumerate(value):
            _check(f"{name}[{index}]", item, element)
    elif kind == "boolean":
        if not isinstance(value, bool):
            raise ToolError(f"Argument {name!r} must be true or false.")
    else:
        raise ToolError(f"Argument {name!r} has an unsupported type.")
    if "enum" in spec and value not in spec["enum"]:
        raise ToolError(f"Argument {name!r} must be one of {spec['enum']}.")


def _check_range(name: str, spec: dict[str, Any], value: float) -> None:
    if "minimum" in spec and value < spec["minimum"]:
        raise ToolError(f"Argument {name!r} must be at least {spec['minimum']}.")
    if "maximum" in spec and value > spec["maximum"]:
        raise ToolError(f"Argument {name!r} must be at most {spec['maximum']}.")
