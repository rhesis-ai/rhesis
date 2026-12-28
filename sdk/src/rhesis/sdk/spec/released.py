"""Read a test as rhesis-sdk 0.24.0 and its API wrote it.

0.24.0 had two kinds of test: a Single-Turn one with a ``prompt``, and a Multi-Turn one with
a goal in its ``test_configuration``. ``upgrade_fields`` turns either into ``messages``,
``simulation`` and ``expect``, so scripts and clients written for 0.24.0 keep working. It
refuses what has no single meaning today rather than guess.
"""

from typing import Any, Dict, List, Mapping, Optional

from rhesis.sdk.enums import TestType

#: Fields 0.24.0 had that ``upgrade_fields`` converts.
RELEASED_FIELDS = (
    "prompt",
    "test_type",
    "test_configuration",
    "category",
    "min_turns",
    "max_turns",
    "expected_tool_calls",
    "expected_tool_calls_per_turn",
)
#: 0.24.0's limit names, and today's.
RENAMED_LIMITS = {"min_turns": "min_messages", "max_turns": "max_messages"}
_SIMULATION = ("goal", "restrictions", "instructions", "scenario", *RENAMED_LIMITS)


def _plain(name: str, value: Any) -> Dict[str, Any]:
    """An object field as a dict of what it sets; the API also took models' JSON."""
    if hasattr(value, "model_dump"):
        value = value.model_dump(exclude_none=True)
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be an object")
    return {key: item for key, item in value.items() if item is not None}


def released_test_type(value: Any) -> Optional[TestType]:
    """``value`` as a 0.24.0 test type, however it was spelled ("multi_turn", "Multi-Turn")."""
    if isinstance(value, Mapping):
        value = value.get("type_value")
    if value is None or isinstance(value, TestType):
        return value
    try:
        return TestType(str(value).replace("_", "-").title())
    except ValueError:
        choices = " or ".join(kind.value for kind in TestType)
        raise ValueError(f"test_type must be {choices}, not {value!r}") from None


def _refuse_mixed(data: Mapping[str, Any], old: str, *new: str) -> None:
    mixed = [name for name in new if data.get(name)]
    if mixed:
        raise ValueError(f"Pass {old} (from rhesis-sdk 0.24.0) or {', '.join(mixed)}, not both")


def _simulated(data: Dict[str, Any], config: Dict[str, Any]) -> None:
    fields = {name: config[name] for name in _SIMULATION if config.get(name) not in (None, "")}
    if "goal" in data:
        # Test(goal=...): a shorthand that is still there; only the limits were renamed.
        data.update({RENAMED_LIMITS.get(name, name): value for name, value in fields.items()})
    else:
        _refuse_mixed(data, "test_configuration", "simulation")
        data["simulation"] = {
            RENAMED_LIMITS.get(name, name): value for name, value in fields.items()
        }
    calls = config.get("expected_tool_calls")
    per_turn: Optional[List[Any]] = config.get("expected_tool_calls_per_turn")
    if calls is None and per_turn is not None:
        # A simulated turn has nowhere to hold calls of its own.
        calls = [call for turn in per_turn for call in turn or ()]
    if calls is not None:
        _refuse_mixed(data, "expected_tool_calls", "expect")
        data["expect"] = {"tool_calls": calls}


def _written(data: Dict[str, Any], prompt: Dict[str, Any], config: Dict[str, Any]) -> None:
    _refuse_mixed(data, "prompt", "messages", "input", "expect", "simulation")
    for name in _SIMULATION:
        # Test(prompt=..., goal=""): a Single-Turn test never read these.
        data.pop(name, None)
    data["messages"] = [{"role": "user", "content": prompt.get("content") or ""}]
    reply = {
        "response": prompt.get("expected_response"),
        "tool_calls": config.get("expected_tool_calls"),
    }
    reply = {name: value for name, value in reply.items() if value is not None}
    # Set even when it says nothing: a new prompt replaces the old one's expected response.
    data["expect"] = {"replies": [reply]} if reply else {}
    if prompt.get("language_code"):
        data.setdefault("language_code", prompt["language_code"])


def _taken_prompt(data: Dict[str, Any], old: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if "prompt" not in old:
        return None
    prompt = old["prompt"]
    prompt = {"content": prompt} if isinstance(prompt, str) else _plain("prompt", prompt)
    # The bulk API also took the answer beside the prompt.
    beside = data.pop("expected_response", None)
    if beside is not None:
        prompt.setdefault("expected_response", beside)
    return prompt


def prompt_alone(data: Mapping[str, Any]) -> bool:
    """Whether an update sends a 0.24.0 prompt and says nothing of the test's tool calls, which
    0.24.0 stored apart from it and so kept."""
    calls = ("test_configuration", "expected_tool_calls", "expected_tool_calls_per_turn")
    return data.get("prompt") is not None and all(data.get(name) is None for name in calls)


def upgrade_fields(data: Mapping[str, Any]) -> Dict[str, Any]:
    """``data`` with 0.24.0's test fields written as today's; the other fields are untouched.
    A field sent as null says nothing and is dropped. Raises ``ValueError`` for a test that
    mixes both shapes or has both a prompt and a goal."""
    from rhesis.sdk.synthesizers.generation import topic_path

    old = {name: data[name] for name in RELEASED_FIELDS if data.get(name) is not None}
    data = {name: value for name, value in data.items() if name not in RELEASED_FIELDS}
    if not old:
        return data
    if "category" in old:
        category, topic = old["category"], data.get("topic")
        category = category.get("name") if isinstance(category, Mapping) else category
        topic = " > ".join(topic) if isinstance(topic, list) else topic
        topic = topic.get("name") if isinstance(topic, Mapping) else topic
        data["topic"] = topic_path(category, topic)
    config = _plain("test_configuration", old.get("test_configuration") or {})
    for name in (*RENAMED_LIMITS, "expected_tool_calls", "expected_tool_calls_per_turn"):
        if name in old:
            config[name] = old[name]
    prompt = _taken_prompt(data, old)
    kind = released_test_type(old.get("test_type"))
    has_goal = bool(config.get("goal") or data.get("goal"))
    simulates = kind is TestType.MULTI_TURN if kind else has_goal
    if simulates and prompt is not None:
        raise ValueError(
            "A test with both a prompt and a goal: Multi-Turn tests never sent their prompt. "
            "Leave one out, or write messages and simulation to use both"
        )
    if simulates and (config or has_goal):
        _simulated(data, config)
        if kind is not None:
            # Named outright, it is the whole test: an update drops the messages it had.
            _refuse_mixed(data, "test_type Multi-Turn", "messages", "input")
            data["messages"] = []
            data.setdefault("expect", {})
    elif prompt is not None:
        if config.get("expected_tool_calls_per_turn") is not None:
            raise ValueError("expected_tool_calls_per_turn is for Multi-Turn tests")
        _written(data, prompt, config)
        if kind is not None:
            data["simulation"] = None
    elif config:
        raise ValueError(
            "test_configuration and expected_tool_calls belong with a goal or a prompt. "
            "Otherwise write expected calls in expect.tool_calls or expect.replies, and a "
            "simulation's fields in simulation"
        )
    return data
