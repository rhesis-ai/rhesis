"""A test's shape on the backend: ``rhesis.sdk.spec.TestSpec`` read from and written to the
test's columns.

Every API write path builds a ``TestSpec`` (which applies the spec rules), checks the one rule the
SDK can't (a test metric's name can't be a project metric's), and stores it with
``spec_columns``.
"""

from typing import Any, Dict, List, Mapping, Optional, Tuple

from pydantic import ValidationError
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.models.test import (
    SIMULATION_FIELDS,
    expect_of,
    history_places,
    simulation_of,
)
from rhesis.sdk.spec import Expect, Message, MessageRole, Simulation, TestMetric, TestSpec

#: Fields of the shape on a test payload.
SPEC_FIELDS = ("messages", "simulation", "expect", "metrics")

#: Nothing yet: the base a create builds on.
EMPTY_SPEC = TestSpec.model_construct(messages=[], simulation=None, expect=Expect(), metrics=[])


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
    tests carried over from before the rules did (a conversation with no goal)."""
    return build_spec(
        messages=test.messages or [],
        simulation=simulation_of(test),
        expect=expect_of(test),
        metrics=test.metrics or [],
    )


def spec_columns(spec: TestSpec) -> Dict[str, Any]:
    """The test columns that store ``spec``."""
    simulation = spec.simulation
    expect = spec.expect.model_dump(mode="json", exclude_none=True)
    if not expect.get("replies"):
        expect.pop("replies", None)
    columns: Dict[str, Any] = {
        "messages": [_message(message) for message in spec.messages],
        "simulate": simulation is not None,
        "expect_data": expect,
        "metrics": [metric.model_dump(mode="json", exclude_none=True) for metric in spec.metrics],
    }
    for field in SIMULATION_FIELDS:
        columns[field] = getattr(simulation, field) if simulation is not None else None
    return columns


def _message(message: Message) -> Dict[str, Any]:
    dumped = message.model_dump(mode="json")
    if not dumped.get("files"):
        dumped.pop("files", None)
    return dumped


def spec_from_payload(
    data: Mapping[str, Any], existing: Optional[TestSpec] = None
) -> Optional[TestSpec]:
    """The spec a create (``existing`` None) or update payload asks for, or None when an update
    doesn't touch the shape. A field left out of an update keeps its stored value."""
    if any(field in data for field in SPEC_FIELDS):
        base = existing or EMPTY_SPEC
        # An explicit null clears a field; only a simulation can be absent.
        return build_spec(
            messages=_dumped(data["messages"] or []) if "messages" in data else base.messages,
            simulation=_dumped(data["simulation"]) if "simulation" in data else base.simulation,
            expect=_dumped(data["expect"] or {}) if "expect" in data else base.expect,
            metrics=_kept_ids(_dumped(data["metrics"] or []), base.metrics)
            if "metrics" in data
            else base.metrics,
        )
    # A create must still describe a test; an update may leave the shape alone.
    return build_spec() if existing is None else None


def keep_expected_calls(data: Dict[str, Any], stored: Optional[Mapping[str, Any]]) -> None:
    """Carry the stored expected tool calls and documents into an update that replaces a test's
    only message."""
    stored = stored or {}
    expect = dict(data.get("expect") or {})
    if stored.get("tool_calls") is not None:
        expect["tool_calls"] = stored["tool_calls"]
    # The prompt becomes the last message, so it takes what that reply expects.
    last = (stored.get("replies") or [{}])[-1]
    kept = {key: last[key] for key in ("tool_calls", "retrievals") if last.get(key) is not None}
    if kept:
        reply = next(iter(expect.get("replies") or []), {})
        expect["replies"] = [{**reply, **kept}]
    data["expect"] = expect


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
    if isinstance(value, (Message, Simulation, Expect, TestMetric)):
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


def stored_spec(test: Any) -> TestSpec:
    """The stored test as a base for an update, even when it breaks a rule today (a simulated
    test carried over without a goal), so the update can fix it."""
    try:
        return spec_of(test)
    except SpecError:
        simulation = simulation_of(test)
        return TestSpec.model_construct(
            messages=[Message.model_validate(message) for message in test.messages or []],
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
) -> None:
    """Replace the shape fields of a create or update payload with the columns that store it,
    validating the shape and the test metric names. ``existing`` is the stored test on an
    update."""
    if existing is None:
        for field in SPEC_FIELDS:
            if field in test_data and test_data[field] is None:
                del test_data[field]
    base = stored_spec(existing) if existing is not None else None
    spec = spec_from_payload(test_data, base)
    for field in SPEC_FIELDS:
        test_data.pop(field, None)
    if spec is None:
        return
    check_metric_names(db, spec, organization_id, project_id)
    test_data.update(spec_columns(spec))


def first_exchange(messages: Any, expect: Any = None) -> Tuple[Optional[str], Optional[str]]:
    """Stored messages' first sent user message and the reply it expects. History (a user
    message an assistant message follows) is skipped."""
    messages = [m for m in messages if isinstance(m, dict)] if isinstance(messages, list) else []
    replies = (expect or {}).get("replies") if isinstance(expect, dict) else None
    users = [m for m in messages if m.get("role") == MessageRole.USER]
    history = history_places(messages)
    for place, message in enumerate(users):
        if place in history:
            continue
        reply = replies[place] if isinstance(replies, list) and place < len(replies) else None
        return message.get("content"), (reply or {}).get("response")
    return None, None


def result_exchange(result: Any) -> Tuple[Optional[str], Optional[str]]:
    """What a result's test asked and the answer it expects: the goal of a test with a
    simulation, else its first sent message. Read from the spec it ran with, else its live
    test's."""
    if result.test_spec:
        fields = result.test_spec
    elif result.test is not None:
        fields = {field: getattr(result.test, field, None) for field in SPEC_FIELDS}
    else:
        return None, None
    simulation = fields.get("simulation")
    if simulation:
        return (simulation or {}).get("goal"), None
    return first_exchange(fields.get("messages") or [], fields.get("expect"))
