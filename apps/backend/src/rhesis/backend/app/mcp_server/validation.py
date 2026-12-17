"""Tool arguments checked against the tool's input schema, with errors a coding agent can act
on: which field, what it expected and what it got.

The MCP library's own check reports only jsonschema's message, such as "'What is X?' is not
valid under any of the given schemas", which names neither the field nor the shape.
"""

from typing import Any, Iterable, Optional

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError, best_match

#: Errors listed in one answer; the rest are counted.
_SHOWN = 3
_VALUE_CHARS = 60

_JSON_TYPES = {
    dict: "an object",
    list: "a list",
    str: "a string",
    bool: "true or false",
    int: "a number",
    float: "a number",
    type(None): "null",
}


def _where(error: ValidationError) -> str:
    path = ""
    for part in error.absolute_path:
        path += f"[{part}]" if isinstance(part, int) else (f".{part}" if path else str(part))
    return path or "arguments"


def _kind(value: Any) -> str:
    return _JSON_TYPES.get(type(value), type(value).__name__)


def _shape(schema: Any) -> str:
    """A schema in a few words: "a string", "an object with content", "a list of strings"."""
    if not isinstance(schema, dict):
        return "a value"
    options = schema.get("anyOf") or schema.get("oneOf")
    if options:
        shapes = [_shape(o) for o in options if o.get("type") != "null"]
        return ", or ".join(dict.fromkeys(shapes)) or "null"
    if "enum" in schema:
        return "one of " + ", ".join(repr(v) for v in schema["enum"][:8])
    kind = schema.get("type")
    if kind == "object":
        required = schema.get("required") or []
        return "an object with " + ", ".join(required) if required else "an object"
    if kind == "array":
        item = _shape(schema.get("items"))
        return "a list" if item == "a value" else f"a list of {item.removeprefix('a ')}s"
    if kind in ("integer", "number"):
        return "a number"
    if kind == "boolean":
        return "true or false"
    if kind == "string":
        return "a string"
    return "a value"


def _clip(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= _VALUE_CHARS else text[: _VALUE_CHARS - 1] + "…"


def _describe(error: ValidationError) -> str:
    where = _where(error)
    if error.validator == "required":
        return f"{where}: {error.message.split(' ', 1)[0]} is required"
    if error.validator == "additionalProperties":
        return f"{where}: {error.message}"
    if error.validator in ("type", "anyOf", "oneOf"):
        return f"{where}: expected {_shape(error.schema)}, got {_kind(error.instance)}"
    if error.validator == "enum":
        return f"{where}: expected {_shape(error.schema)}, got {_clip(error.instance)}"
    return f"{where}: {error.message}"


def input_problem(arguments: dict, schema: dict) -> Optional[str]:
    """None when *arguments* fit *schema*, else one line per problem found."""
    errors: Iterable[ValidationError] = Draft202012Validator(schema).iter_errors(arguments)
    found = sorted(errors, key=lambda e: list(e.absolute_path), reverse=False)
    if not found:
        return None
    # anyOf/oneOf failures carry the reasons of each branch; best_match picks the one to
    # report when the field itself is the right type but a nested part is wrong.
    lines = []
    for error in found[:_SHOWN]:
        if error.validator in ("anyOf", "oneOf") and isinstance(error.instance, (dict, list)):
            error = best_match(error.context) or error
        lines.append(_describe(error))
    more = len(found) - _SHOWN
    if more > 0:
        lines.append(f"and {more} more")
    return "Input validation error: " + "; ".join(lines)
