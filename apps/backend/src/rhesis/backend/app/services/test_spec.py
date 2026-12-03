"""A test's shape on the backend: ``rhesis.sdk.spec.TestSpec`` read from and written to the
test's columns.

Every write path builds a ``TestSpec`` (which applies the spec rules), checks the one rule the
SDK can't (a test metric's name can't be a project metric's), and stores it with
``spec_columns``. Clients still sending the old shape (``prompt``, ``test_configuration``,
``test_type``) go through ``spec_from_legacy``; the old columns are kept filled from the spec by
the write paths for readers that haven't moved yet. Both go once every client and reader
speaks the new shape.
"""

from typing import Any, Dict, List, Mapping, Optional

from pydantic import ValidationError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestType
from rhesis.sdk.spec import Expect, Simulation, TestMetric, TestSpec, Turn

#: Fields of the new shape on a test payload.
SPEC_FIELDS = ("turns", "simulation", "expect", "metrics")
#: Fields of the old shape a payload may still carry.
LEGACY_FIELDS = ("prompt", "prompt_id", "test_configuration", "test_type", "test_type_id")

SIMULATION_FIELDS = ("instructions", "scenario", "min_turns", "max_turns")
#: The test-level expect fields stored in the ``expect`` JSONB column; goal and restrictions
#: have columns of their own.
EXPECT_DATA_FIELDS = {"tool_calls", "contract"}

EXPECTED_TOOL_CALLS = "expected_tool_calls"
EXPECTED_TOOL_CALLS_PER_TURN = "expected_tool_calls_per_turn"


class SpecError(ValueError):
    """A test payload that breaks the spec rules; the message names the field."""


def _described(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(loc) for loc in e['loc']) or 'test'}: {e['msg']}" for e in error.errors()
    )


def build_spec(**fields: Any) -> TestSpec:
    """A ``TestSpec`` from its fields, raising ``SpecError`` with every broken rule."""
    try:
        return TestSpec(**fields)
    except ValidationError as e:
        raise SpecError(_described(e)) from e


def simulation_of(test: Any) -> Optional[Dict[str, Any]]:
    if not test.simulate:
        return None
    values = {field: getattr(test, field) for field in SIMULATION_FIELDS}
    return {key: value for key, value in values.items() if value is not None}


def expect_of(test: Any) -> Dict[str, Any]:
    values = {**(test.expect_data or {}), "goal": test.goal, "restrictions": test.restrictions}
    return {key: value for key, value in values.items() if value is not None}


def spec_of(test: Any) -> TestSpec:
    """The stored test as a ``TestSpec``. Raises ``SpecError`` when it breaks a rule, as a few
    tests carried over from before the rules did (a multi-turn test with no goal)."""
    return build_spec(
        turns=test.turns or [],
        simulation=simulation_of(test),
        expect=expect_of(test),
        metrics=test.metrics or [],
    )


def spec_columns(spec: TestSpec) -> Dict[str, Any]:
    """The test columns that store ``spec``."""
    simulation = spec.simulation
    columns: Dict[str, Any] = {
        "turns": [turn.model_dump(mode="json", exclude_none=True) for turn in spec.turns],
        "simulate": simulation is not None,
        "goal": spec.expect.goal,
        "restrictions": spec.expect.restrictions,
        "expect_data": spec.expect.model_dump(
            mode="json", exclude_none=True, include=EXPECT_DATA_FIELDS
        ),
        "metrics": [metric.model_dump(mode="json", exclude_none=True) for metric in spec.metrics],
    }
    for field in SIMULATION_FIELDS:
        columns[field] = getattr(simulation, field) if simulation is not None else None
    return columns


def _flat_tool_calls(config: Mapping[str, Any]) -> Optional[List[Any]]:
    """A multi-turn config's expected calls: its own list, else its per-turn lists in order.
    A simulated turn has nowhere to hold its own calls, so per-turn lists join into one."""
    calls = config.get(EXPECTED_TOOL_CALLS)
    if calls is not None:
        return calls
    per_turn = config.get(EXPECTED_TOOL_CALLS_PER_TURN)
    if not per_turn:
        return None
    return [call for turn in per_turn if turn for call in turn]


def _simulated_from_config(config: Mapping[str, Any], existing: Optional[TestSpec]) -> TestSpec:
    contract = existing.expect.contract if existing is not None else None
    return build_spec(
        simulation={key: config[key] for key in SIMULATION_FIELDS if key in config},
        expect={
            "goal": config.get("goal"),
            "restrictions": config.get("restrictions"),
            "tool_calls": _flat_tool_calls(config),
            "contract": contract,
        },
        metrics=existing.metrics if existing is not None else [],
    )


def _is_simulated(
    test_type: Optional[str],
    config: Optional[Mapping[str, Any]],
    has_prompt: bool,
    existing: Optional[TestSpec],
) -> bool:
    if test_type:
        return TestType.get_value(test_type) == TestType.MULTI_TURN.value
    if config is not None and "goal" in config:
        return True
    if config is not None or has_prompt:
        return False
    return existing is not None and existing.simulation is not None


def spec_from_legacy(
    data: Mapping[str, Any],
    prompt: Optional[Any],
    existing: Optional[TestSpec] = None,
) -> TestSpec:
    """The spec an old-shape payload describes, on top of ``existing`` for an update.

    ``prompt`` is the payload's prompt row (or a mapping with ``content`` and
    ``expected_response``), if it named one. A multi-turn payload becomes a simulation with no
    turns; a single-turn one becomes one turn.
    """
    config = data.get("test_configuration")
    if not isinstance(config, Mapping):
        config = None if "test_configuration" not in data else {}
    if _is_simulated(data.get("test_type"), config, prompt is not None, existing):
        if config is None and existing is not None:
            config = legacy_configuration(existing) or {}
        return _simulated_from_config(config or {}, existing)

    first = existing.turns[0] if existing is not None and existing.turns else None
    content = _field(prompt, "content") if prompt is not None else None
    response = _field(prompt, "expected_response") if prompt is not None else None
    if prompt is None and first is not None:
        content, response = first.input, first.expect.response
    tool_calls = config.get(EXPECTED_TOOL_CALLS) if config is not None else None
    if config is None and first is not None:
        tool_calls = first.expect.tool_calls
    turns = []
    if content is not None:
        turns.append(
            {
                "input": content,
                "files": first.files if first is not None else [],
                "expect": {"response": response, "tool_calls": tool_calls},
            }
        )
    return build_spec(turns=turns, metrics=existing.metrics if existing is not None else [])


def _field(source: Any, name: str) -> Any:
    return source.get(name) if isinstance(source, Mapping) else getattr(source, name, None)


def spec_from_payload(
    data: Mapping[str, Any],
    prompt: Optional[Any],
    existing: Optional[TestSpec] = None,
) -> Optional[TestSpec]:
    """The spec a create or update payload asks for, or None when it doesn't touch the shape.

    New fields win over old ones; a field left out of an update keeps its stored value.
    """
    if any(field in data for field in SPEC_FIELDS):
        base = existing or TestSpec.model_construct(
            turns=[], simulation=None, expect=Expect(), metrics=[]
        )
        # An explicit null clears a field; only a simulation can be absent.
        return build_spec(
            turns=_dumped(data["turns"] or []) if "turns" in data else base.turns,
            simulation=_dumped(data["simulation"]) if "simulation" in data else base.simulation,
            expect=_dumped(data["expect"] or {}) if "expect" in data else base.expect,
            metrics=_dumped(data["metrics"] or []) if "metrics" in data else base.metrics,
        )
    if any(field in data for field in LEGACY_FIELDS):
        return spec_from_legacy(data, prompt, existing)
    return None


def _dumped(value: Any) -> Any:
    """Plain data for a model or list of models, so ``TestSpec`` re-validates it whole."""
    if isinstance(value, list):
        return [_dumped(item) for item in value]
    if isinstance(value, (Turn, Simulation, Expect, TestMetric)):
        return value.model_dump(mode="json", exclude_unset=True)
    return value


def check_metric_names(
    db: Session, spec: TestSpec, organization_id: str, project_id: Optional[str]
) -> None:
    """Refuse a test metric named like a project metric: results and insights key on names."""
    names = {metric.name.lower() for metric in spec.metrics}
    if not names:
        return
    query = db.query(models.Metric.name).filter(
        models.Metric.organization_id == organization_id,
        models.Metric.deleted_at.is_(None),
        func.lower(models.Metric.name).in_(names),
    )
    if project_id:
        query = query.filter(
            or_(models.Metric.project_id == project_id, models.Metric.project_id.is_(None))
        )
    clash = query.first()
    if clash is not None:
        raise SpecError(
            f"metrics: '{clash.name}' is the name of a project metric; give this test's metric "
            "another name"
        )


def legacy_configuration(spec: TestSpec) -> Optional[Dict[str, Any]]:
    """The old ``test_configuration`` for ``spec``: the simulation for a simulated test, the
    first turn's expected tool calls for a scripted one."""
    if spec.simulation is not None:
        values = {
            "goal": spec.expect.goal,
            "restrictions": spec.expect.restrictions,
            **spec.simulation.model_dump(exclude_none=True),
            EXPECTED_TOOL_CALLS: _dump_calls(spec.expect.tool_calls),
        }
        return {key: value for key, value in values.items() if value is not None}
    first = spec.turns[0] if spec.turns else None
    calls = _dump_calls(first.expect.tool_calls) if first is not None else None
    return {EXPECTED_TOOL_CALLS: calls} if calls is not None else None


def _dump_calls(calls: Optional[List[Any]]) -> Optional[List[Dict[str, Any]]]:
    if calls is None:
        return None
    return [call.model_dump(mode="json", exclude_none=True) for call in calls]


def legacy_test_type(spec: TestSpec) -> str:
    return (TestType.MULTI_TURN if spec.simulation is not None else TestType.SINGLE_TURN).value


def legacy_prompt(spec: TestSpec) -> Optional[Dict[str, Any]]:
    """The old prompt payload for ``spec``: its first turn, unless it simulates."""
    if spec.simulation is not None or not spec.turns:
        return None
    first = spec.turns[0]
    return {"content": first.input, "expected_response": first.expect.response}


def stored_spec(test: Any) -> TestSpec:
    """The stored test as a base for an update, even when it breaks a rule today."""
    try:
        return spec_of(test)
    except SpecError:
        return TestSpec.model_construct(
            turns=[Turn.model_validate(turn) for turn in test.turns or []],
            simulation=None,
            expect=Expect(),
            metrics=[TestMetric.model_validate(metric) for metric in test.metrics or []],
        )


def resolve_spec_fields(
    db: Session,
    test_data: Dict[str, Any],
    organization_id: str,
    project_id: Optional[str],
    existing: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """Replace the shape fields of a create or update payload with the columns that store it.

    Validates the shape and the test metric names. For a payload in the new shape, returns the
    old prompt payload the caller stores as ``prompt_id`` (``{}`` for none); otherwise None.
    """
    if existing is None:
        for field in (*SPEC_FIELDS, *LEGACY_FIELDS):
            if field in test_data and test_data[field] is None:
                del test_data[field]
    new_shape = any(field in test_data for field in SPEC_FIELDS)
    prompt = None
    if not new_shape:
        prompt_id = test_data.get("prompt_id")
        prompt = test_data.get("prompt") or (
            db.get(models.Prompt, prompt_id) if prompt_id else None
        )
    base = stored_spec(existing) if existing is not None else None
    spec = spec_from_payload(test_data, prompt, base)
    for field in SPEC_FIELDS:
        test_data.pop(field, None)
    if spec is None and existing is None:
        spec = build_spec()
    if spec is None:
        return None
    check_metric_names(db, spec, organization_id, project_id)
    test_data.update(spec_columns(spec))
    test_data["test_type"] = legacy_test_type(spec)
    test_data.pop("test_type_id", None)
    if not new_shape:
        return None
    test_data["test_configuration"] = legacy_configuration(spec)
    return legacy_prompt(spec) or {}


def sync_tests_from_prompt(db: Session, prompt: Any) -> None:
    """Carry an edit made through ``/prompts`` onto the one-turn tests that use the prompt, as
    editing a prompt changed them before tests had turns."""
    from rhesis.backend.app.crud.test import get_scripted_tests_using_prompt

    for test in get_scripted_tests_using_prompt(db, prompt.id):
        spec = spec_from_legacy({}, prompt, stored_spec(test))
        for column, value in spec_columns(spec).items():
            setattr(test, column, value)
    db.flush()
