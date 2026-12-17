"""Pre-dispatch checks on tool arguments.

Catches the argument mistakes that the server is guaranteed to reject, so
the agent gets an exact message instead of a raw 422 it has to decode.

Deliberately narrow: only missing required fields are reported. Types and
enum values are left alone because the API normalises a lot of what looks
wrong here -- ``"multi_turn"`` and ``"multi-turn"`` both resolve to
``Multi-Turn``, and numeric strings coerce to integers. Rejecting those
locally would invent failures the server would have accepted, which is the
opposite of the point.

The one type this does act on is an argument the model JSON-encoded, which
``parse_encoded_arguments`` decodes rather than reports.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

# Cap on how many array items to inspect. Bulk payloads run to hundreds of
# tests and the first few are representative -- if item 0 is missing
# ``category``, item 87 almost certainly is too.
_MAX_ITEMS_CHECKED = 5

# A stand-in the model wrote before the real id existed, such as
# "pending_id_resolution" or "<metric id>", which the server rejects with a 422.
# Real ids are not all hex (nano_id, conversation_id), but every real one has a
# digit and none has brackets, braces or spaces.
_PLACEHOLDER_ID = re.compile(r"[^0-9]*|.*[<>{}\s].*")


def _unwrap_optional(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Return the single non-null variant of an ``anyOf``/``oneOf``."""
    for key in ("anyOf", "oneOf"):
        if key in schema:
            variants = [v for v in schema[key] if v.get("type") != "null"]
            if len(variants) == 1:
                return variants[0]
    return schema


def _missing_required(
    value: Dict[str, Any],
    schema: Dict[str, Any],
    path: str,
) -> List[str]:
    """Collect required properties absent from ``value``, recursively."""
    errors: List[str] = []
    required = schema.get("required", [])
    properties = schema.get("properties", {})

    for name in required:
        if value.get(name) is None:
            errors.append(f"{path}{name}")

    for name, prop_schema in properties.items():
        child = value.get(name)
        if child is None:
            continue
        inner = _unwrap_optional(prop_schema)

        if isinstance(child, dict) and inner.get("properties"):
            errors.extend(_missing_required(child, inner, f"{path}{name}."))
        elif isinstance(child, list) and inner.get("type") == "array":
            items = _unwrap_optional(inner.get("items", {}))
            if not items.get("properties"):
                continue
            for i, item in enumerate(child[:_MAX_ITEMS_CHECKED]):
                if isinstance(item, dict):
                    errors.extend(_missing_required(item, items, f"{path}{name}[{i}]."))

    return errors


def find_missing_arguments(
    arguments: Dict[str, Any],
    input_schema: Optional[Dict[str, Any]],
) -> Optional[str]:
    """Return an error message naming missing required fields, or None.

    Args:
        arguments: The arguments the agent intends to send.
        input_schema: The tool's JSON Schema. ``None`` or a schema with no
            ``required`` list means nothing to check.
    """
    if not input_schema:
        return None

    missing = _missing_required(arguments, input_schema, "")
    if not missing:
        return None

    fields = ", ".join(missing)
    if not arguments:
        return (
            f"No arguments were received, but this tool requires: {fields}. "
            "Re-send the call with the arguments as a valid JSON object."
        )
    return (
        f"Missing required argument(s): {fields}. "
        "Add them and call the tool again; do not re-send the same payload."
    )


def find_placeholder_ids(arguments: Dict[str, Any]) -> Optional[str]:
    """Return an error for an ``*_id`` argument that holds no real id, else None."""
    for key, value in arguments.items():
        if key.endswith("_id") and isinstance(value, str) and value:
            if _PLACEHOLDER_ID.fullmatch(value):
                return (
                    f"{key}={value!r} is not an id. Use the id a previous tool call "
                    "returned; if the entity is created in this same step, call this "
                    "tool in a later step, after the create has returned its id."
                )
    return None


# The JSON types worth decoding from a string. Scalars are left alone, since
# "0.5" for a number is what the API already coerces, and reading a plain string
# as encoded would mangle any description that happens to open with a brace.
_ENCODED_TYPES: Dict[str, type] = {"object": dict, "array": list}


def parse_encoded_arguments(
    arguments: Dict[str, Any],
    input_schema: Optional[Dict[str, Any]],
) -> List[str]:
    """Decode arguments the model JSON-encoded, in place. Returns the names fixed.

    The whole argument object is presented to the model as a JSON string (see
    ``ToolArguments``), which teaches it to encode a nested object the same way,
    so a field declared as an object arrives as ``'{"threshold": 0.5}'`` and the
    server answers 422. The model reads that and sends the call again, a step
    later, having changed nothing but the quoting.

    Only a string that parses to the type the schema declares is replaced. A
    field that could legitimately be a string, one that parses to something
    else, and one that is not JSON at all are all left for validation to report.
    """
    if not arguments or not isinstance(input_schema, dict):
        return []
    properties = input_schema.get("properties")
    if not isinstance(properties, dict):
        return []

    fixed: List[str] = []
    for key, value in arguments.items():
        if not isinstance(value, str):
            continue
        spec = properties.get(key)
        if not isinstance(spec, dict):
            continue
        # A field with alternatives may accept the string as written.
        if any(alt in spec for alt in ("anyOf", "oneOf", "allOf")):
            continue
        # A declared ["object", "null"] is a list, which is no kind of dict key.
        declared = spec.get("type")
        if not isinstance(declared, str):
            continue
        expected = _ENCODED_TYPES.get(declared)
        if expected is None:
            continue
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, expected):
            arguments[key] = parsed
            fixed.append(key)
    return fixed
