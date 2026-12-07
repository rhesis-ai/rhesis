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

from rhesis.sdk.entities.test import SPEC_FIELDS, Test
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
)
#: Columns written for every test, even when empty.
_ALWAYS = ("topic", "requirement")
#: Columns that hold JSON in a CSV row.
_JSON_COLUMNS = ("turns", "expected_tool_calls", "metrics")
_SIMULATION_COLUMNS = ("instructions", "scenario", "min_turns", "max_turns")
_TRUE = frozenset({"true", "yes", "1", "y"})

# The old export's name for a simulated test's type.
_OLD_CONVERSATION_TYPE = "Multi-Turn"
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
    if "metrics" in record:
        row["metrics"] = _json(record["metrics"])
    return {key: str(value) for key, value in row.items() if value is not None}


def csv_columns(rows: List[Dict[str, str]]) -> List[str]:
    """The columns ``rows`` need, in ``CSV_COLUMNS`` order."""
    used = {key for row in rows for key in row}
    return [column for column in CSV_COLUMNS if column in _ALWAYS or column in used]


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _parsed(value: Any) -> Any:
    """A CSV cell's JSON, or the value as it is."""
    return json.loads(value) if isinstance(value, str) else value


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
    config = entry.pop("test_configuration", None) or {}
    for name in ("goal", "restrictions", *_SIMULATION_COLUMNS):
        old[name] = config.get(name)
    test_type = entry.pop("test_type", None)
    if "simulate" not in entry and "turns" not in entry:
        has_input = not _blank(old.get("input")) or "input" in entry
        goal = config.get("goal") or entry.get("goal")
        old["simulate"] = test_type == _OLD_CONVERSATION_TYPE or (
            test_type is None and not has_input and not _blank(goal)
        )
    calls = config.get(_OLD_CONFIG_TOOL_CALLS)
    per_turn = config.get(_OLD_CONFIG_TOOL_CALLS_PER_TURN)
    if calls is None and per_turn:
        calls = [c for t in per_turn if t for c in t] if old.get("simulate") else per_turn[0]
    old["old_tool_calls"] = calls
    return {key: value for key, value in old.items() if not _blank(value)}


def _with_old_tool_calls(kwargs: Dict[str, Any], calls: List[Any]) -> None:
    """An old config's calls: the whole conversation's on a simulation, else turn 1's."""
    if kwargs.get("simulate"):
        kwargs["expect"] = {**(kwargs.get("expect") or {}), "tool_calls": calls}
    elif "input" in kwargs:
        response = kwargs.pop("expected_response", None)
        turn = {"input": kwargs.pop("input"), "expect": {"response": response, "tool_calls": calls}}
        kwargs["turns"] = [turn]


def _simulate(value: Any) -> Optional[bool]:
    if value is None or isinstance(value, bool):
        return value
    return str(value).strip().lower() in _TRUE


def from_record(entry: Any) -> Optional[Test]:
    """A test from a JSON record or a CSV row, new or old; None for an empty entry."""
    if not isinstance(entry, dict):
        return None
    from rhesis.sdk.synthesizers.content import topic_path

    entry = {key: value for key, value in entry.items() if not _blank(value)}
    if not entry:
        return None
    fields = {**_old_shape(entry), **entry}
    old_calls = fields.pop("old_tool_calls", None)
    for column in _JSON_COLUMNS:
        if column in fields:
            fields[column] = _parsed(fields[column])
    kwargs = {key: value for key, value in fields.items() if key in _TEST_KWARGS}
    kwargs["topic"] = topic_path(fields.get("category"), fields.get("topic"))
    kwargs.setdefault("origin", TestOrigin.IMPORT)
    kwargs["simulate"] = _simulate(fields.get("simulate"))
    if "expected_tool_calls" in fields:
        kwargs["expect"] = {
            **(kwargs.get("expect") or {}),
            "tool_calls": fields["expected_tool_calls"],
        }
    if old_calls is not None:
        _with_old_tool_calls(kwargs, old_calls)
    return Test(**kwargs)


#: What a record may pass to ``Test``: its fields and its shorthands.
_TEST_KWARGS = frozenset(
    {
        *(name for name in Test.model_fields if name not in ("id", "files")),
        "input",
        "expected_response",
        "goal",
        "restrictions",
        *_SIMULATION_COLUMNS,
    }
)
