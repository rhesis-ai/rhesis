"""Row transformation helpers for file import.

Handles column renaming (apply_mapping) and flat-to-nested normalisation.
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def has_goal(row: Dict[str, Any]) -> bool:
    """Whether a row is a conversation: it has a goal."""
    return bool(str(row.get("goal") or "").strip())


def apply_mapping(
    rows: List[Dict[str, Any]],
    mapping: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Rename columns in each row according to the mapping.

    Columns not in the mapping are preserved as-is (they may be
    nested JSON keys like "prompt" that don't need renaming).
    """
    if not mapping:
        return rows

    result = []
    for row in rows:
        new_row: Dict[str, Any] = {}
        for key, value in row.items():
            target = mapping.get(key, key)
            new_row[target] = value
        result.append(new_row)
    return result


#: Conversation fields a row carries flat.
CONVERSATION_FIELDS = ("goal", "instructions", "restrictions", "scenario", "min_turns", "max_turns")


def _flatten_old_configuration(row: Dict[str, Any]) -> None:
    """Files exported before tests had turns nest the conversation fields in a
    ``test_configuration`` object; a flat column wins over it."""
    nested = row.pop("test_configuration", None)
    if isinstance(nested, str):
        try:
            nested = json.loads(nested)
        except json.JSONDecodeError:
            return
    if isinstance(nested, dict):
        for field in CONVERSATION_FIELDS:
            if nested.get(field) is not None and not str(row.get(field) or "").strip():
                row[field] = nested[field]


def parse_turn_config(value: str) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Parse a turn-config value into (min_turns, max_turns).

    Either element may be None when only one bound is specified.

    Supported formats:
    - "3"              → (3, 3)         single integer → exact turn count
    - "3 turns"        → (3, 3)         with unit word
    - "2-5"            → (2, 5)         hyphen/en-dash range
    - "2–5"            → (2, 5)         em-dash range
    - "2 to 5"         → (2, 5)         word range
    - "2..5"           → (2, 5)         dot range
    - "min 2, max 5"   → (2, 5)         labelled pair (comma or space separated)
    - "min:2 max:5"    → (2, 5)         colon-labelled pair
    - "max 5"          → (None, 5)      max only
    - "max:5"          → (None, 5)
    - "min 2"          → (2, None)      min only
    - "min:2"          → (2, None)

    Returns None if the value cannot be parsed.
    """
    v = value.strip().lower()

    # Labelled pair: "min 2, max 5" / "min:2 max:5" / "min=2,max=5" etc.
    min_match = re.search(r"min\s*[=:]\s*(\d+)", v)
    max_match = re.search(r"max\s*[=:]\s*(\d+)", v)
    # Also accept bare "min 2" / "max 5" (space separator, no punctuation)
    if not min_match:
        min_match = re.search(r"\bmin\s+(\d+)", v)
    if not max_match:
        max_match = re.search(r"\bmax\s+(\d+)", v)

    if min_match or max_match:
        min_v = int(min_match.group(1)) if min_match else None
        max_v = int(max_match.group(1)) if max_match else None
        return min_v, max_v

    # Range formats: "2-5", "2–5", "2 - 5", "2..5", "2 to 5"
    range_match = re.match(r"^(\d+)\s*(?:[-–]|\.\.|\bto\b)\s*(\d+)$", v)
    if range_match:
        return int(range_match.group(1)), int(range_match.group(2))

    # Single integer, optionally followed by a unit word ("3", "3 turns", "3 turn")
    single_match = re.match(r"^(\d+)(?:\s+turns?)?$", v)
    if single_match:
        n = int(single_match.group(1))
        return n, n

    return None


def _read_turns(row: Dict[str, Any]) -> None:
    """A ``turns`` cell holds JSON text in CSV and Excel. A number or a range there is an
    old turn count, read as ``max_turns``. Anything else stays as it is, for the validator
    to name."""
    value = row.get("turns")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(int(value)) if float(value).is_integer() else str(value)
    if not isinstance(value, str):
        return
    text = value.strip()
    if not text:
        row.pop("turns")
    elif text.startswith(("[", "{")):
        try:
            row["turns"] = json.loads(text)
        except json.JSONDecodeError:
            pass
    elif parse_turn_config(text) is not None:
        row.pop("turns")
        if not str(row.get("max_turns") or "").strip():
            row["max_turns"] = text


def normalize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize flat format to the nested format expected by the SDK.

    Converts input/expected_response/language_code into a nested ``prompt``
    dict if they aren't already nested, and reads a ``turns`` cell as JSON.
    """
    result = dict(row)
    _flatten_old_configuration(result)
    _read_turns(result)

    # If we have flat prompt fields, build the nested prompt object
    prompt_content = result.pop("input", None)
    expected_response = result.pop("expected_response", None)
    language_code = result.pop("language_code", None)

    # If prompt_content is itself a dict (e.g. {"content": "text"}),
    # unwrap it so we don't double-nest.
    if isinstance(prompt_content, dict):
        nested = prompt_content
        prompt_content = nested.get("content")
        if not expected_response:
            expected_response = nested.get("expected_response")
        if not language_code:
            language_code = nested.get("language_code")

    if prompt_content and "prompt" not in result:
        prompt: Dict[str, Any] = {"content": prompt_content}
        if expected_response:
            prompt["expected_response"] = expected_response
        if language_code:
            prompt["language_code"] = language_code
        result["prompt"] = prompt
    elif "prompt" in result and isinstance(result["prompt"], dict):
        # Unwrap double-nesting: if prompt.content is itself a dict
        # with a "content" key, flatten it to the inner value.
        inner = result["prompt"].get("content")
        if isinstance(inner, dict) and "content" in inner:
            flattened = dict(inner)
            for k, v in result["prompt"].items():
                if k != "content" and k not in flattened:
                    flattened[k] = v
            result["prompt"] = flattened

        # Merge any flat fields into existing prompt dict
        if expected_response and "expected_response" not in result["prompt"]:
            result["prompt"]["expected_response"] = expected_response
        if language_code and "language_code" not in result["prompt"]:
            result["prompt"]["language_code"] = language_code

    if language_code and "prompt" not in result:
        # A row of written turns or with a goal has no prompt to carry its language.
        result["language_code"] = language_code
    return result
