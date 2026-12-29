"""Row transformation helpers for file import.

Handles column renaming (apply_mapping) and the leniency the SDK reader lacks.
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


def apply_mapping(
    rows: List[Dict[str, Any]],
    mapping: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Rename columns in each row according to the mapping.

    Columns not in the mapping are preserved as-is (they may be
    nested JSON keys like "prompt" that don't need renaming). Columns
    mapped to an empty target were skipped by the user and are dropped.
    """
    if not mapping:
        return rows

    result = []
    for row in rows:
        new_row: Dict[str, Any] = {}
        for key, value in row.items():
            target = mapping.get(key, key)
            if target:
                new_row[target] = value
        result.append(new_row)
    return result


def parse_turn_config(value: str) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Parse a message-limit value into (min_messages, max_messages).

    Either element may be None when only one bound is specified.

    Supported formats:
    - "3"              → (3, 3)         single integer → exact count
    - "3 turns"        → (3, 3)         with unit word ("turn(s)" or "message(s)")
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

    # Single integer, optionally followed by a unit word ("3", "3 turns", "3 messages")
    single_match = re.match(r"^(\d+)(?:\s+(?:turns?|messages?))?$", v)
    if single_match:
        n = int(single_match.group(1))
        return n, n

    return None


def _number_as_text(value: Any) -> Any:
    """Excel cells and JSON values arrive as numbers; a count is read as text."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(int(value)) if float(value).is_integer() else str(value)
    return value


#: Limit columns as files exported before tests were messages name them.
_OLD_LIMITS = {"min_turns": "min_messages", "max_turns": "max_messages"}


def _read_conversation(row: Dict[str, Any], column: str) -> None:
    """A ``messages`` (or old ``turns``) cell holds JSON text in CSV and Excel. A number or
    a range there is a message limit, read as ``max_messages``. Anything else stays as it
    is, for the validator to name."""
    value = _number_as_text(row.get(column))
    if not isinstance(value, str):
        return
    text = value.strip()
    if not text:
        row.pop(column)
    elif text.startswith(("[", "{")):
        try:
            row[column] = json.loads(text)
        except json.JSONDecodeError:
            pass
    elif parse_turn_config(text) is not None:
        row.pop(column)
        if not str(row.get("max_messages") or "").strip():
            row["max_messages"] = text


def _split_limit_range(row: Dict[str, Any]) -> None:
    """A ``max_messages`` cell like ``2-5`` sets both bounds. One number is the maximum
    alone, as the SDK writes it."""
    raw = _number_as_text(row.get("max_messages"))
    if not isinstance(raw, str) or not raw.strip():
        return
    parsed = parse_turn_config(raw)
    if parsed is None:
        return
    low, high = parsed
    if low is not None and low != high and not str(row.get("min_messages") or "").strip():
        row["min_messages"] = low
    if high is None:
        row.pop("max_messages")
    else:
        row["max_messages"] = high


def _read_metadata(row: Dict[str, Any]) -> None:
    """Metadata text that isn't a JSON object is kept as notes."""
    value = row.get("metadata")
    if not isinstance(value, str) or not value.strip():
        return
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = None
    row["metadata"] = parsed if isinstance(parsed, dict) else {"notes": value}


def normalize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """The leniency only the platform's import has, before the SDK's reader takes the row: a
    count in ``messages`` or ``turns``, a range in ``max_messages``, and plain-text
    metadata."""
    result = dict(row)
    if isinstance(result.get("input"), dict) and "prompt" not in result:
        # An old export's nested prompt, mapped to input by its column name.
        result["prompt"] = result.pop("input")
    for old, new in _OLD_LIMITS.items():
        if old in result and not str(result.get(new) or "").strip():
            result[new] = result.pop(old)
    _read_conversation(result, "messages")
    _read_conversation(result, "turns")
    _split_limit_range(result)
    _read_metadata(result)
    return result
