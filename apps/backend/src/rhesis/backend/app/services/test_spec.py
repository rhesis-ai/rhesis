"""A test's shape on the backend: ``rhesis.sdk.spec.TestSpec`` read from and written to the
test's columns.

Every API write path builds a ``TestSpec`` (which applies the spec rules), checks the one rule the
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
from rhesis.backend.app.models.test import SIMULATION_FIELDS, expect_of, simulation_of
from rhesis.backend.app.schemas.multi_turn_test_config import (
    EXPECTED_TOOL_CALLS_KEY,
    EXPECTED_TOOL_CALLS_PER_TURN_KEY,
)
from rhesis.sdk.spec import Expect, Simulation, TestMetric, TestSpec, Turn

#: Fields of the new shape on a test payload.
SPEC_FIELDS = ("turns", "simulation", "expect", "metrics")
#: Fields of the old shape a payload may still carry.
LEGACY_FIELDS = ("prompt", "prompt_id", "test_configuration", "test_type", "test_type_id")
#: Old-shape fields that describe the test, so a payload can't send them beside the new shape.
LEGACY_SHAPE_FIELDS = ("prompt", "test_configuration", "test_type")

#: The test-level expect fields stored in the ``expect`` JSONB column; goal and restrictions
#: have columns of their own.
EXPECT_DATA_FIELDS = {"tool_calls", "contract"}

#: Nothing yet: the base a create builds on.
EMPTY_SPEC = TestSpec.model_construct(turns=[], simulation=None, expect=Expect(), metrics=[])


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
    calls = config.get(EXPECTED_TOOL_CALLS_KEY)
    if calls is not None:
        return calls
    per_turn = config.get(EXPECTED_TOOL_CALLS_PER_TURN_KEY)
    if not per_turn:
        return None
    return [call for turn in per_turn if turn for call in turn]


def _simulated_from_config(
    config: Mapping[str, Any], turns: List[Dict[str, Any]], base: TestSpec
) -> TestSpec:
    if not str(config.get("goal") or "").strip():
        # Named in the caller's shape: it never sent ``expect``.
        raise SpecError("test_configuration.goal is required for a multi-turn test")
    return build_spec(
        turns=turns,
        simulation={key: config[key] for key in SIMULATION_FIELDS if key in config},
        expect={
            "goal": config.get("goal"),
            "restrictions": config.get("restrictions"),
            "tool_calls": _flat_tool_calls(config),
            "contract": base.expect.contract,
        },
        metrics=_dumped(base.metrics),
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
    if existing is not None and existing.simulation is not None:
        return not has_prompt or bool(existing.turns)
    return False


def spec_from_legacy(
    data: Mapping[str, Any],
    prompt: Optional[Any],
    existing: Optional[TestSpec] = None,
) -> TestSpec:
    """The spec an old-shape payload describes, on top of ``existing`` for an update.

    The old shape only reaches the first turn and the simulation, so everything else the
    stored test has (later turns, given replies, test-level expectations, metrics) is kept.
    ``prompt`` is the payload's prompt row (or a mapping with ``content`` and
    ``expected_response``), if it named one.
    """
    base = existing or EMPTY_SPEC
    config = data.get("test_configuration")
    if not isinstance(config, Mapping):
        # A config that was sent but isn't an object clears it; one left out keeps the stored.
        config = None if "test_configuration" not in data else {}
    turns = _first_turn_updated(_dumped(base.turns), prompt, config)
    if _is_simulated(data.get("test_type"), config, prompt is not None, existing):
        return _simulated_from_config(_merged_config(base, config or {}), turns, base)
    if not turns:
        # Old clients could save a test with no prompt (one that only carries files); the old
        # shape keeps that until it goes.
        return TestSpec.model_construct(
            turns=[], simulation=None, expect=base.expect, metrics=base.metrics
        )
    return build_spec(turns=turns, expect=_dumped(base.expect), metrics=_dumped(base.metrics))


def _merged_config(base: TestSpec, config: Mapping[str, Any]) -> Dict[str, Any]:
    """Old clients send a whole config; a partial one keeps the stored values it leaves out."""
    stored = (legacy_configuration(base) or {}) if base.simulation is not None else {}
    if EXPECTED_TOOL_CALLS_PER_TURN_KEY in config and EXPECTED_TOOL_CALLS_KEY not in config:
        # The stored joined list would win over the per-turn lists sent to replace it.
        stored.pop(EXPECTED_TOOL_CALLS_KEY, None)
    return {**stored, **config}


def _first_turn_updated(
    turns: List[Dict[str, Any]], prompt: Optional[Any], config: Optional[Mapping[str, Any]]
) -> List[Dict[str, Any]]:
    """``turns`` with the first one taking the prompt and the config's expected calls."""
    first = turns[0] if turns else {}
    expect = dict(first.get("expect") or {})
    if prompt is not None:
        first["input"] = _field(prompt, "content")
        expect["response"] = _field(prompt, "expected_response")
    if config is not None and "goal" not in config:
        expect["tool_calls"] = config.get(EXPECTED_TOOL_CALLS_KEY)
    if first:
        first["expect"] = expect
        turns[:1] = [first]
    return turns


def _field(source: Any, name: str) -> Any:
    return source.get(name) if isinstance(source, Mapping) else getattr(source, name, None)


def spec_from_payload(
    data: Mapping[str, Any],
    prompt: Optional[Any],
    existing: Optional[TestSpec] = None,
) -> Optional[TestSpec]:
    """The spec a create (``existing`` None) or update payload asks for, or None when an update
    doesn't touch the shape.

    A payload is in one shape: new fields beside old ones are refused. A field left out of an
    update keeps its stored value.
    """
    _check_one_shape(data)
    if any(field in data for field in SPEC_FIELDS):
        base = existing or EMPTY_SPEC
        # An explicit null clears a field; only a simulation can be absent.
        return build_spec(
            turns=_dumped(data["turns"] or []) if "turns" in data else base.turns,
            simulation=_dumped(data["simulation"]) if "simulation" in data else base.simulation,
            expect=_dumped(data["expect"] or {}) if "expect" in data else base.expect,
            metrics=_kept_ids(_dumped(data["metrics"] or []), base.metrics)
            if "metrics" in data
            else base.metrics,
        )
    if any(field in data for field in LEGACY_FIELDS):
        return spec_from_legacy(data, prompt, existing)
    # A create must still describe a test; an update may leave the shape alone.
    return build_spec() if existing is None else None


def _check_one_shape(data: Mapping[str, Any]) -> None:
    new = [field for field in SPEC_FIELDS if field in data]
    old = [field for field in LEGACY_SHAPE_FIELDS if data.get(field) is not None]
    if new and old:
        raise SpecError(
            f"{', '.join(old)}: the old test shape can't be sent with {', '.join(new)}; "
            "describe the test with turns, simulation, expect and metrics only"
        )


def _kept_ids(metrics: List[Dict[str, Any]], stored: List[TestMetric]) -> List[Dict[str, Any]]:
    """A metric sent without its id keeps the stored one of the same name: results key on it."""
    ids = {metric.name.lower(): str(metric.id) for metric in stored}
    for metric in metrics:
        if "id" not in metric and str(metric.get("name", "")).lower() in ids:
            metric["id"] = ids[metric["name"].lower()]
    return metrics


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


def check_project_metric_name(
    db: Session, name: Optional[str], organization_id: str, project_id: Optional[str]
) -> None:
    """The reverse of ``check_metric_names``: a project metric can't take a test metric's name."""
    from rhesis.backend.app.crud.test import test_metric_name_taken

    if name and test_metric_name_taken(db, name, organization_id, project_id):
        raise SpecError(f"name: a test already has its own metric called '{name}'")


def legacy_configuration(spec: TestSpec) -> Optional[Dict[str, Any]]:
    """The old ``test_configuration`` for ``spec``: the simulation for a simulated test, the
    first turn's expected tool calls for a scripted one."""
    if spec.simulation is not None:
        values = {
            "goal": spec.expect.goal,
            "restrictions": spec.expect.restrictions,
            **spec.simulation.model_dump(exclude_none=True),
            EXPECTED_TOOL_CALLS_KEY: _dump_calls(spec.expect.tool_calls),
        }
        return {key: value for key, value in values.items() if value is not None}
    first = spec.turns[0] if spec.turns else None
    calls = _dump_calls(first.expect.tool_calls) if first is not None else None
    return {EXPECTED_TOOL_CALLS_KEY: calls} if calls is not None else None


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
    """The stored test as a base for an update, even when it breaks a rule today (a simulated
    test carried over without a goal), so the update can fix it."""
    try:
        return spec_of(test)
    except SpecError:
        simulation = simulation_of(test)
        return TestSpec.model_construct(
            turns=[Turn.model_validate(turn) for turn in test.turns or []],
            simulation=Simulation.model_validate(simulation) if simulation is not None else None,
            expect=Expect.model_validate(expect_of(test)),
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
    from rhesis.backend.app.crud.test import get_scripted_tests_using_prompt, set_test_columns

    for test in get_scripted_tests_using_prompt(db, prompt.id):
        set_test_columns(db, test, spec_columns(spec_from_legacy({}, prompt, stored_spec(test))))
