"""Payload building and comparison shared by every entity step."""

from __future__ import annotations

import hashlib
import json
from typing import Any

# Never copied: identity, ownership and server-computed fields. Users differ per instance and
# the backend rejects foreign user ids with 400.
DROP_ALWAYS = frozenset(
    {
        "id",
        "nano_id",
        "organization_id",
        "user_id",
        "owner_id",
        "assignee_id",
        "status_id",
        "created_at",
        "updated_at",
        "counts",
        "tags",
        "owner",
        "assignee",
        "user",
        "status",
        "organization",
        "project",
        "project_id",
    }
)


def clean(d: dict, allowed: set[str], extra_drop: frozenset[str] = frozenset()) -> dict:
    """Keep the fields the target's create schema accepts, minus identity and None values."""
    return {
        k: v
        for k, v in d.items()
        if k in allowed and k not in DROP_ALWAYS and k not in extra_drop and v is not None
    }


def subset_equal(want: Any, have: Any) -> bool:
    """True if every key in `want` matches `have`. The server may add keys we never send."""
    if isinstance(want, dict):
        if not isinstance(have, dict):
            return False
        return all(subset_equal(v, have.get(k)) for k, v in want.items())
    if isinstance(want, float) or isinstance(have, float):
        try:
            return float(want) == float(have)
        except (TypeError, ValueError):
            return False
    return want == have


def values_equal(want: Any, have: Any) -> bool:
    """Exact match, so a key removed from a dict on the source counts as a change."""
    if isinstance(want, dict):
        return (
            isinstance(have, dict)
            and want.keys() == have.keys()
            and all(values_equal(v, have[k]) for k, v in want.items())
        )
    if isinstance(want, list):
        return (
            isinstance(have, list)
            and len(want) == len(have)
            and all(values_equal(a, b) for a, b in zip(want, have, strict=True))
        )
    if isinstance(want, float) or isinstance(have, float):
        try:
            return float(want) == float(have)
        except (TypeError, ValueError):
            return False
    return want == have


# A test's shape. The server fills in the parts a test doesn't set, as nulls and empty lists.
SPEC_FIELDS = frozenset({"messages", "simulation", "expect"})
# Fields the server writes its own keys into, so only the keys we send are compared.
SERVER_EXTENDED_FIELDS = frozenset({"endpoint_metadata"})


def changed_fields(want: dict, have: dict) -> list[str]:
    """Top-level fields of `want` that differ on the target. Fields the target has but `want`
    lacks are ignored: the server adds many (ids, nested objects, counts)."""

    def same(k: str, v: Any) -> bool:
        if k in SERVER_EXTENDED_FIELDS:
            return subset_equal(v, have.get(k))
        if k == "attached_metric_ids":
            return set(v) == set(have.get(k) or [])
        if k in SPEC_FIELDS:
            return values_equal(_said(v), _said(have.get(k)))
        return values_equal(v, have.get(k))

    return [k for k, v in want.items() if not same(k, v)]


def lookup_value(obj: Any) -> Any:
    """Type lookups come back as nested objects. We send and compare the type_value string."""
    if isinstance(obj, dict):
        return obj.get("type_value")
    return obj


def name_of(obj: Any) -> str | None:
    return obj.get("name") if isinstance(obj, dict) else None


# The text fields of an older source's multi-turn config, which the backend strips.
CONFIG_TEXT_FIELDS = ("goal", "instructions", "restrictions", "scenario")
# An older config's simulation fields, and their names on the target.
SIMULATION_FIELDS = {
    **{name: name for name in CONFIG_TEXT_FIELDS},
    "min_turns": "min_messages",
    "max_turns": "max_messages",
}
# A simulation's message limit when it leaves it out (rhesis.sdk.spec DEFAULT_MAX_MESSAGES).
DEFAULT_MAX_MESSAGES = 10


def normalize_config(config: Any) -> dict:
    """An older source's multi-turn config the way the backend stored it: blank text and null
    turn limits left out, so they don't count as a change forever."""
    if not isinstance(config, dict):
        return {}
    out = {k: _without_nulls(v) for k, v in config.items() if v is not None}
    for k in CONFIG_TEXT_FIELDS:
        if isinstance(out.get(k), str):
            out[k] = out[k].strip()
            if not out[k]:
                del out[k]
    if "goal" in out:
        out.setdefault("max_turns", DEFAULT_MAX_MESSAGES)
    return out


def _without_nulls(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(v) for v in value]
    return value


def _said(value: Any) -> Any:
    """What a part of a test's shape says: without nulls, empty objects, and empty `files` and
    `replies`. An empty `tool_calls` stays, since it expects no calls, and so does an empty item
    of a list, since replies go by place."""
    if isinstance(value, dict):
        out = {k: _said(v) for k, v in value.items()}
        return {
            k: v
            for k, v in out.items()
            if v not in (None, {}) and not (v == [] and k != "tool_calls")
        }
    if isinstance(value, list):
        return [_said(v) for v in value]
    return value


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else value


def _config_calls(config: dict) -> list | None:
    """An old config's expected calls: its own list, else its per-turn lists joined."""
    if config.get("expected_tool_calls") is not None:
        return config["expected_tool_calls"]
    per_turn = config.get("expected_tool_calls_per_turn")
    return [call for turn in per_turn or [] if turn for call in turn] or None


def spec_of(test: dict, prompt: dict | None) -> dict:
    """A test's messages, simulation and expect as the target stores them. An older source's
    test is read from its prompt and config: the prompt is its one message, and a config with a
    goal gives it a simulation. Files are left out; they aren't copied."""
    if "messages" in test:
        return {
            "messages": [{**m, "files": []} for m in test["messages"] or []],
            "simulation": test.get("simulation"),
            "expect": test.get("expect") or {},
        }
    config = normalize_config(test.get("test_configuration"))
    simulated = "goal" in config
    messages: list = []
    expect: dict = {}
    if prompt and _text(prompt.get("content")):
        messages = [{"role": "user", "content": prompt["content"], "files": []}]
        reply = {"response": _text(prompt.get("expected_response"))}
        if not simulated:
            reply["tool_calls"] = config.get("expected_tool_calls")
        reply = _said(reply)
        expect = {"replies": [reply]} if reply else {}
    if not simulated:
        return {"messages": messages, "simulation": None, "expect": expect}
    calls = _config_calls(config)
    if calls is not None:
        expect["tool_calls"] = calls
    simulation = {new: config[old] for old, new in SIMULATION_FIELDS.items() if old in config}
    return {"messages": messages, "simulation": simulation, "expect": expect}


def test_fingerprint(test: dict, prompt: dict | None, topic: str | None = None) -> str:
    """Natural key of a test, for matching when the state file has no entry for it. `topic`
    overrides the test's own topic name, for a category folded into the path."""
    blob = json.dumps(
        [
            _said(spec_of(test, prompt)),
            name_of(test.get("requirement")),
            topic if topic is not None else name_of(test.get("topic")),
            test.get("test_parameters") or None,
            test.get("test_metadata") or None,
        ],
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(blob.encode()).hexdigest()
