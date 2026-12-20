"""Tests as CSV rows and JSON records, for a test set's import and export.

A JSON record is the test's own shape (``turns``, ``simulation``, ``expect``, ``metrics``)
with its labels. A CSV row is flat: a one-turn question fills ``input`` and
``expected_response``, and anything a flat row can't hold (several turns, given replies,
files, per-turn tool calls, metrics) is written as JSON in its own column. Files exported
before tests had turns (``prompt``, ``test_configuration``, ``test_type``, a ``category``
column) still import.
"""

import json
from typing import Any, Dict, List, Optional

from rhesis.sdk.entities.test import (
    EXPECT_SHORTHANDS,
    SIMULATION_SHORTHANDS,
    SPEC_FIELDS,
    TURN_SHORTHANDS,
    Test,
)
from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.spec import Turn

#: CSV columns, in the order they are written. Columns no test uses are left out.
CSV_COLUMNS = (
    "topic",
    "requirement",
    "input",
    "expected_response",
    "turns",
    "goal",
    "restrictions",
    "expected_tool_calls",
    "simulate",
    "instructions",
    "scenario",
    "min_turns",
    "max_turns",
    "metrics",
    "language_code",
    "metadata",
    "test_parameters",
)
#: Columns written for every test, even when empty.
_ALWAYS = ("topic", "requirement")
#: Columns that hold JSON in a CSV row.
_JSON_COLUMNS = ("turns", "expected_tool_calls", "metrics", "metadata", "test_parameters")
_TRUE = frozenset({"true", "yes", "1", "y"})
#: What a record may pass to ``Test``: its fields and its shorthands.
_TEST_KWARGS = frozenset(
    {
        *(name for name in Test.model_fields if name not in ("id", "files")),
        *TURN_SHORTHANDS,
        *EXPECT_SHORTHANDS,
        *SIMULATION_SHORTHANDS,
    }
)

#: Every key ``from_record`` reads; anything else in a record is left out.
RECORD_KEYS = frozenset(
    {
        *_TEST_KWARGS,
        "category",
        "simulate",
        "expected_tool_calls",
        "prompt",
        "prompt_content",
        "test_configuration",
        "test_type",
    }
)

#: The old shape's type names: one exchange, or a simulated conversation.
OLD_ONE_TURN_TYPE = "Single-Turn"
OLD_CONVERSATION_TYPE = "Multi-Turn"
_OLD_CONFIG_TOOL_CALLS = "expected_tool_calls"
_OLD_CONFIG_TOOL_CALLS_PER_TURN = "expected_tool_calls_per_turn"


def record_of(test: Test) -> Dict[str, Any]:
    """A test as a JSON record: its labels and its shape, leaving out what is unset."""
    return test.model_dump(
        mode="json",
        exclude_none=True,
        exclude_defaults=True,
        include={
            "topic",
            "requirement",
            "origin",
            "language_code",
            "metadata",
            "test_parameters",
            *SPEC_FIELDS,
        },
    )


def _is_plain_question(turns: List[Turn]) -> bool:
    if len(turns) != 1:
        return False
    turn = turns[0]
    return not turn.is_given and not turn.files and turn.expect.tool_calls is None


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def row_of(test: Test) -> Dict[str, str]:
    """A test as a CSV row; values a test doesn't set are left out."""
    record = record_of(test)
    row: Dict[str, Any] = {"topic": test.topic, "requirement": test.requirement}
    if _is_plain_question(test.turns):
        row["input"] = test.turns[0].input
        row["expected_response"] = test.turns[0].expect.response
    elif test.turns:
        row["turns"] = _json(record["turns"])
    expect = record.get("expect", {})
    row["goal"] = expect.get("goal")
    row["restrictions"] = expect.get("restrictions")
    if "tool_calls" in expect:
        row["expected_tool_calls"] = _json(expect["tool_calls"])
    if test.simulation is not None:
        row["simulate"] = "true"
        row.update(record["simulation"])
    for column in ("metrics", "metadata", "test_parameters"):
        if column in record:
            row[column] = _json(record[column])
    row["language_code"] = record.get("language_code")
    return {key: str(value) for key, value in row.items() if value is not None}


def csv_columns(rows: List[Dict[str, str]]) -> List[str]:
    """The columns ``rows`` need, in ``CSV_COLUMNS`` order."""
    used = {key for row in rows for key in row}
    return [column for column in CSV_COLUMNS if column in _ALWAYS or column in used]


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def unread_keys(entry: Dict[str, Any]) -> List[str]:
    """The keys of ``entry`` holding a value that ``from_record`` doesn't read."""
    return [key for key, value in entry.items() if key not in RECORD_KEYS and not _blank(value)]


def _parsed(column: str, text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"{column} isn't valid JSON: {e}") from e


def _old_config(entry: Dict[str, Any]) -> Dict[str, Any]:
    config = entry.pop("test_configuration", None)
    # CSV and Excel cells hold it as JSON text.
    if isinstance(config, str):
        config = _parsed("test_configuration", config)
    if config is None:
        return {}
    if not isinstance(config, dict):
        raise ValueError("test_configuration must be a JSON object")
    return config


def _old_simulates(
    entry: Dict[str, Any], old: Dict[str, Any], config: Dict[str, Any], test_type: Any
) -> bool:
    """Whether a row that doesn't say ``simulate`` is a simulation: an old conversation type,
    a simulation field set, or a goal with nothing to send."""
    if str(test_type).casefold() == OLD_CONVERSATION_TYPE.casefold():
        return True
    if any(not _blank(old.get(name)) or name in entry for name in SIMULATION_SHORTHANDS):
        return True
    has_input = not _blank(old.get("input")) or "input" in entry or "turns" in entry
    goal = config.get("goal") or entry.get("goal")
    return test_type is None and not has_input and not _blank(goal)


def _old_shape(entry: Dict[str, Any]) -> Dict[str, Any]:
    """An old export's prompt, test configuration and test type, taken out of ``entry`` and
    returned as the columns a new row has."""
    old: Dict[str, Any] = {}
    prompt = entry.pop("prompt", None)
    if isinstance(prompt, dict):
        old.update(
            input=prompt.get("content"),
            expected_response=prompt.get("expected_response"),
            language_code=prompt.get("language_code"),
        )
    if "prompt_content" in entry:
        old["input"] = entry.pop("prompt_content")
    config = _old_config(entry)
    for name in ("goal", "restrictions", *SIMULATION_SHORTHANDS):
        old[name] = config.get(name)
    test_type = entry.pop("test_type", None)
    unsaid = "simulate" not in entry and "simulation" not in entry
    if unsaid and _old_simulates(entry, old, config, test_type):
        old["simulate"] = True
    calls = config.get(_OLD_CONFIG_TOOL_CALLS)
    per_turn = config.get(_OLD_CONFIG_TOOL_CALLS_PER_TURN)
    if calls is None and per_turn:
        calls = [c for t in per_turn if t for c in t] if old.get("simulate") else per_turn[0]
    if calls is not None and old.get("simulate"):
        old["expected_tool_calls"] = calls
    elif calls is not None and not _blank(old.get("input")):
        # A one-turn test's calls were its turn's.
        expect = {"response": old.pop("expected_response", None), "tool_calls": calls}
        old["turns"] = [{"input": old.pop("input"), "expect": expect}]
    return {key: value for key, value in old.items() if not _blank(value)}


def _simulate(value: Any) -> Optional[bool]:
    if value is None or isinstance(value, bool):
        return value
    return str(value).strip().lower() in _TRUE


def from_record(entry: Any) -> Optional[Test]:
    """A test from a JSON record or a CSV row, new or old; None for an empty entry."""
    if not isinstance(entry, dict):
        return None
    from rhesis.sdk.synthesizers.generation import topic_path

    entry = {key: value for key, value in entry.items() if not _blank(value)}
    if not entry:
        return None
    fields = {**_old_shape(entry), **entry}
    for column in _JSON_COLUMNS:
        if isinstance(fields.get(column), str):
            fields[column] = _parsed(column, fields[column])
    kwargs = {key: value for key, value in fields.items() if key in _TEST_KWARGS}
    kwargs["topic"] = topic_path(fields.get("category"), fields.get("topic"))
    kwargs.setdefault("origin", TestOrigin.IMPORT)
    kwargs["simulate"] = _simulate(fields.get("simulate"))
    if "expected_tool_calls" in fields:
        expect = kwargs.get("expect") or {}
        kwargs["expect"] = {**expect, "tool_calls": fields["expected_tool_calls"]}
    return Test(**kwargs)
