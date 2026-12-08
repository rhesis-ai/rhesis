"""TestData payload builder for file import.

Converts normalised row dicts into the TestData payload format consumed
by bulk_create_test_set, including turn-config value parsing.
"""

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from rhesis.backend.app.models.enums import TestOrigin
from rhesis.backend.app.services.file_import.transforms import has_goal

logger = logging.getLogger(__name__)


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


def _simulated(row: Dict[str, Any]) -> Dict[str, Any]:
    """A conversation row's simulation and expectations."""
    simulation: Dict[str, Any] = {}
    for field in ("instructions", "scenario"):
        value = str(row.get(field) or "").strip()
        if value:
            simulation[field] = value

    raw_min = row.get("min_turns")
    if raw_min is not None and str(raw_min).strip():
        simulation["min_turns"] = int(raw_min)

    raw_max = row.get("max_turns")
    if raw_max is not None and str(raw_max).strip():
        # Support range "2-5" → min_turns=2, max_turns=5;
        # single value "3" → min_turns=3, max_turns=3.
        parsed = parse_turn_config(str(raw_max).strip())
        if parsed is not None:
            min_v, max_v = parsed
            if min_v is not None and "min_turns" not in simulation:
                simulation["min_turns"] = min_v
            if max_v is not None:
                simulation["max_turns"] = max_v

    expect = {
        field: str(row.get(field)).strip()
        for field in ("goal", "restrictions")
        if str(row.get(field) or "").strip()
    }
    return {"turns": [], "simulation": simulation, "expect": expect}


def _scripted(prompt: Dict[str, Any]) -> Dict[str, Any]:
    """A question row's one turn, from its prompt fields."""
    content = prompt.get("content")
    if isinstance(content, dict):
        nested = content if "content" in content else {"content": str(content)}
        prompt = {**prompt, **nested}
    text = str(prompt.get("content") or "").strip()
    if not text:
        return {}
    turn: Dict[str, Any] = {"input": text}
    expected = str(prompt.get("expected_response") or "").strip()
    if expected:
        turn["expect"] = {"response": expected}
    test: Dict[str, Any] = {"turns": [turn]}
    if prompt.get("language_code"):
        test["language_code"] = prompt["language_code"]
    return test


def rows_to_test_data(
    rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Convert normalized rows to the TestData payload format.

    A row with a goal is a simulated conversation, any other a one-turn question; one file
    may mix both. Rows with no prompt, goal, topic or requirement are skipped.
    """
    tests = []
    for row in rows:
        prompt = row.get("prompt") if isinstance(row.get("prompt"), dict) else {}
        topic = row.get("topic", "")
        requirement = row.get("requirement", "")
        is_conversation = has_goal(row)

        if not is_conversation and not any(
            str(v or "").strip() for v in [prompt.get("content"), topic, requirement]
        ):
            continue

        test: Dict[str, Any] = {
            "topic": topic,
            "requirement": requirement,
            "origin": TestOrigin.IMPORT.value,
            **(_simulated(row) if is_conversation else _scripted(prompt)),
        }

        if row.get("metadata"):
            meta = row["metadata"]
            test["metadata"] = meta if isinstance(meta, dict) else {"notes": str(meta)}

        tests.append(test)

    return tests
