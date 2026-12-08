"""TestData payload builder for file import.

Converts normalised row dicts into the TestData payload format consumed
by bulk_create_test_set, including turn-config value parsing.
"""

import logging
from typing import Any, Dict, List

from rhesis.backend.app.models.enums import TestOrigin
from rhesis.backend.app.services.file_import.transforms import has_goal, parse_turn_config
from rhesis.sdk.spec import Turn

logger = logging.getLogger(__name__)


def _simulated(row: Dict[str, Any]) -> Dict[str, Any]:
    """A conversation row's simulation and expectations, after its written turns if any."""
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
    return {"turns": _written_turns(row), "simulation": simulation, "expect": expect}


def _written_turns(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A row's ``turns`` column, each turn in the spec's shape (validated before import)."""
    return [
        Turn.model_validate(turn).model_dump(mode="json", exclude_none=True)
        for turn in row.get("turns") or []
    ]


def _scripted(row: Dict[str, Any], prompt: Dict[str, Any]) -> Dict[str, Any]:
    """A row's written turns, or a question row's one turn from its prompt fields."""
    written = _written_turns(row)
    if written:
        language = {"language_code": prompt["language_code"]} if prompt.get("language_code") else {}
        return {"turns": written, **language}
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

    A row with a goal is a simulated conversation (after its written turns, if it has
    any); a row with turns is a written conversation; any other a one-turn question. One file
    may mix them. Rows with no input, turns, goal, topic or requirement are skipped.
    """
    tests = []
    for row in rows:
        prompt = row.get("prompt") if isinstance(row.get("prompt"), dict) else {}
        topic = row.get("topic", "")
        requirement = row.get("requirement", "")
        is_conversation = has_goal(row)

        if (
            not is_conversation
            and not row.get("turns")
            and not any(str(v or "").strip() for v in [prompt.get("content"), topic, requirement])
        ):
            continue

        test: Dict[str, Any] = {
            "topic": topic,
            "requirement": requirement,
            "origin": TestOrigin.IMPORT.value,
            **(_simulated(row) if is_conversation else _scripted(row, prompt)),
        }

        if row.get("metadata"):
            meta = row["metadata"]
            test["metadata"] = meta if isinstance(meta, dict) else {"notes": str(meta)}

        tests.append(test)

    return tests
