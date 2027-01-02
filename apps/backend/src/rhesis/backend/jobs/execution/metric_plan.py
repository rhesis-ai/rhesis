"""Snapshot which metrics apply to which tests, frozen at dispatch time.

Stored on ``test_run.attributes["metric_plan"]`` so the verdict grid's frame
(requirements, metric rows, column count) is known before any test runs --
before this, the grid could only be built retroactively from recorded
``test_result`` rows, which is what ``app/services/test_run.py`` falls back
to for a run dispatched before this shipped.

Lives under ``jobs/`` rather than ``app/services/`` because it needs
``get_test_metrics``, which is jobs-internal --
see ``apps/backend/AGENTS.md``'s "jobs/ depends on services/utils, never the
reverse" rule.

Plan shape::

    {
      "source": "requirement" | "test_set" | "execution_time" | "none" | "mixed",
      "requirements": [
        {"id", "name", "metrics": [{"key", "name", "id", "ambiguous"}], "test_ids": [...]}
      ],
      "test_order": [test_id, ...],          # every column, in grid order
      "cell_keys": {test_id: {metric_ref: jsonb_key}},
      "metric_backends": ["rhesis", "sdk"],  # distinct backends of metrics that need a model
      "has_multi_turn": bool,
      "left_out": [{"id", "name", "reason"}],  # metrics that can judge none of the tests
    }

``test_ids`` is what scopes a metric row to its own requirement's columns: a
row spans every column in ``test_order``, so without it a row would claim
cells for tests belonging to some other requirement, and (when two
requirements carry a same-named metric) read that other requirement's
verdicts as its own.

``metric_backends`` and ``has_multi_turn`` are what
``app/services/run_models.py`` reads to decide which models the run has to build.

``cell_keys`` maps a metric row to the ``test_metrics`` JSONB key the runtime
will actually store that metric's result under, per test. It is not always
the row's own ``key``: the runtime assigns duplicate-name suffixes *after*
scope filtering (``batch/evaluation.py`` filters, then
``LocalStrategy._generate_unique_metric_keys`` numbers the survivors), so for
two same-named metrics of differing scope the survivor takes the bare name
whichever one it is. A missing entry means the metric does not apply to that
test at all.

Every live multi-turn test also carries a Goal Achievement verdict that
Penelope scores itself, whether or not any requirement lists that metric. It
gets one built-in row of its own, first in the plan and outside any
requirement, spanning every multi-turn test -- a failed goal fails the whole
test, so it must be visible even when every requirement's metrics passed. A
Goal Achievement metric a requirement does list is never scored separately on
a multi-turn test, so its cells there are not-applicable. A re-score scores
the goal the same way, with Penelope's own judge, so it gets the row too.
"""

import uuid
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_run import get_ordered_tests_for_test_set
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services.run_models import metric_backends
from rhesis.backend.jobs.execution.constants import (
    BUILTIN_GOAL_ROW_KEY,
    PENELOPE_EVALUATED_METRICS,
    PENELOPE_GOAL_METRIC_KEY,
)
from rhesis.backend.jobs.execution.executors.data import get_test_metrics
from rhesis.backend.metrics.applicability import (
    applicable,
    expected_tool_calls,
    expected_tool_calls_per_turn,
    misfit_reason,
    required_expectations,
)
from rhesis.sdk.metrics import Expectations

_EMPTY_PLAN: Dict[str, Any] = {
    "source": "none",
    "requirements": [],
    "test_order": [],
    "cell_keys": {},
    "metric_backends": [],
    "has_multi_turn": False,
    "left_out": [],
}


def _assign_metric_keys(metrics: List[models.Metric]) -> List[Tuple[str, models.Metric, bool]]:
    """Mirror ``_generate_unique_metric_keys`` in metrics/strategies/local.py.

    Same stable sort (name, class_name, id) and ``_N`` suffixing, so a
    metric's key here matches the key its result actually lands under.
    ``ambiguous`` is True whenever more than one metric in this group shares
    a base key, including the one that keeps the bare key.
    """
    base_keys = [m.name if m.name and m.name.strip() else m.class_name for m in metrics]
    counts: Dict[str, int] = {}
    for key in base_keys:
        counts[key] = counts.get(key, 0) + 1

    order = sorted(
        range(len(metrics)),
        key=lambda i: (base_keys[i], metrics[i].class_name or "", str(metrics[i].id or "")),
    )
    used: set = set()
    assigned: Dict[int, str] = {}
    for i in order:
        base_key = base_keys[i]
        unique_key = base_key
        counter = 1
        while unique_key in used:
            unique_key = f"{base_key}_{counter}"
            counter += 1
        used.add(unique_key)
        assigned[i] = unique_key

    return [(assigned[i], metrics[i], counts[base_keys[i]] > 1) for i in range(len(metrics))]


def _metric_ref(metric: models.Metric, key: str) -> str:
    """Stable per-row identity for cell_keys, independent of the display key."""
    return str(metric.id) if metric.id else key


def _is_penelope_metric(metric: models.Metric) -> bool:
    return metric.class_name in PENELOPE_EVALUATED_METRICS


def _goal_group(multi_turn_test_ids: List[str]) -> Dict[str, Any]:
    return {
        "id": None,
        "name": PENELOPE_GOAL_METRIC_KEY,
        "metrics": [
            {
                "key": BUILTIN_GOAL_ROW_KEY,
                "name": PENELOPE_GOAL_METRIC_KEY,
                "id": None,
                "ambiguous": False,
                "builtin": True,
            }
        ],
        "test_ids": multi_turn_test_ids,
    }


def _runtime_keys(
    metrics: List[models.Metric], row_key_by_metric: Dict[int, str]
) -> Dict[str, str]:
    """Key the metrics the way the runtime will, so a suffix that only exists
    because of a filtered-out sibling doesn't end up in the lookup."""
    runtime_key_by_metric = {id(m): key for key, m, _ in _assign_metric_keys(metrics)}
    return {_metric_ref(m, row_key_by_metric[id(m)]): runtime_key_by_metric[id(m)] for m in metrics}


def _expectations_by_test(
    db: Session, keyed: List[Tuple[str, models.Metric, bool]], test_ids: List[str]
) -> Dict[str, Expectations]:
    """What each test expects, read only when one of the metrics depends on it."""
    if not any(required_expectations(m) for _, m, _ in keyed):
        return {}
    rows = (
        db.query(models.Test.id, models.Test.test_configuration, models.Prompt.expected_response)
        .outerjoin(models.Prompt, models.Prompt.id == models.Test.prompt_id)
        .filter(models.Test.id.in_([uuid.UUID(t) for t in test_ids]))
    )
    return {
        str(test_id): Expectations(
            # As the evaluation reads it: an empty expected response is none.
            response=expected_response or None,
            goal=(config or {}).get("goal") or None,
            restrictions=(config or {}).get("restrictions") or None,
            tool_calls=expected_tool_calls(config),
            tool_calls_per_turn=expected_tool_calls_per_turn(config),
        )
        for test_id, config, expected_response in rows
    }


def _cell_keys_for_test(
    keyed: List[Tuple[str, models.Metric, bool]],
    multi_turn: bool,
    test_id: str,
    expectations: Optional[Expectations] = None,
) -> Dict[str, str]:
    row_key_by_metric = {id(m): key for key, m, _ in keyed}
    metrics = [m for _, m, _ in keyed]
    # A metric that can't judge the test is not applicable, and keyed without it, as the
    # evaluator leaves it out.
    if not multi_turn:
        return _runtime_keys(applicable(metrics, expectations), row_key_by_metric)

    # A listed Goal Achievement metric is never scored on a multi-turn test --
    # Penelope's own judge is, live or re-scored -- so the other metrics are
    # keyed without it, and the goal reads through the built-in row.
    others = applicable(
        [m for m in metrics if not _is_penelope_metric(m)], expectations, conversation=True
    )
    per_test = _runtime_keys(others, row_key_by_metric)
    per_test[BUILTIN_GOAL_ROW_KEY] = PENELOPE_GOAL_METRIC_KEY
    return per_test


def _left_out_reason(metric: models.Metric, multi_turn: List[bool]) -> Optional[str]:
    """Why the metric judges none of tests of these kinds, each reason once; None when it
    judges one. Penelope scores a listed Goal Achievement metric on a conversation itself."""
    reasons = [
        None if multi and _is_penelope_metric(metric) else misfit_reason(metric, multi)
        for multi in multi_turn
    ]
    return None if None in reasons else " ".join(dict.fromkeys(reasons))


def _left_out(groups: List[Tuple[List[models.Metric], List[bool]]]) -> List[Dict[str, Any]]:
    """The metrics no test of the run can be judged by, once each, and why."""
    judged: set = set()
    left_out: Dict[str, Dict[str, Any]] = {}
    for metrics, multi_turn in groups:
        for metric in metrics:
            ref = _metric_ref(metric, metric.name or metric.class_name)
            reason = _left_out_reason(metric, multi_turn)
            if reason is None:
                judged.add(ref)
            else:
                left_out.setdefault(
                    ref,
                    {
                        "id": str(metric.id) if metric.id else None,
                        "name": metric.name or metric.class_name,
                        "reason": reason,
                    },
                )
    return [entry for ref, entry in left_out.items() if ref not in judged]


def _requirement_names(
    db: Session, requirement_ids: List[str], organization_id: Optional[str]
) -> Dict[str, str]:
    if not requirement_ids:
        return {}
    query = db.query(models.Requirement.id, models.Requirement.name).filter(
        models.Requirement.id.in_([uuid.UUID(r) for r in requirement_ids])
    )
    if organization_id:
        query = query.filter(models.Requirement.organization_id == uuid.UUID(str(organization_id)))
    return {str(rid): name for rid, name in query.all()}


def build_metric_plan(
    db: Session,
    test_config: TestConfiguration,
    test_set: TestSet,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Dict[str, Any]:
    """Snapshot which metrics apply to which tests, frozen at dispatch.

    Metric resolution is delegated to ``get_test_metrics`` per requirement
    group rather than once for the whole run: its three-level priority
    (execution-time config > test set > requirement) is evaluated against a
    specific test, so asking one arbitrary "sample" test would let a single
    requirement-less test collapse the entire plan to zero rows.

    Restores ``db.info['_scope']`` on the way out. ``get_test_metrics`` calls
    ``bind_scope_to_session``, and this runs inside the FastAPI request that
    dispatches the run -- leaving that bound would apply a stale project
    filter to every later query on the request's session (see
    ``apps/backend/AGENTS.md``, "Side-channel and in-request scope binding").
    """
    scope_before = db.info.get("_scope")
    try:
        return _build_metric_plan(db, test_config, test_set, organization_id, user_id)
    finally:
        if scope_before is None:
            db.info.pop("_scope", None)
        else:
            db.info["_scope"] = scope_before


def _build_metric_plan(
    db: Session,
    test_config: TestConfiguration,
    test_set: TestSet,
    organization_id: Optional[str],
    user_id: Optional[str],
) -> Dict[str, Any]:
    from rhesis.backend.app.services.test_set import (
        run_test_ids,
        tagged_test_filter,
        tagged_test_match,
    )

    ordered = get_ordered_tests_for_test_set(
        db,
        test_set.id,
        organization_id,
        tagged_test_filter(test_config.attributes),
        run_test_ids(test_config.attributes),
        match=tagged_test_match(test_config.attributes),
    )
    test_order = [test_id for test_id, _, _ in ordered]
    if not ordered:
        return {**_EMPTY_PLAN, "test_order": test_order}

    tests_by_group: Dict[Optional[str], List[str]] = {}
    is_multi_turn_by_test: Dict[str, bool] = {}
    for test_id, req_id, is_multi_turn in ordered:
        tests_by_group.setdefault(req_id, []).append(test_id)
        is_multi_turn_by_test[test_id] = is_multi_turn

    requirement_ids = sorted(g for g in tests_by_group if g is not None)
    groups: List[Optional[str]] = requirement_ids + ([None] if None in tests_by_group else [])
    requirement_names = _requirement_names(db, requirement_ids, organization_id)

    requirements_payload: List[Dict[str, Any]] = []
    cell_keys: Dict[str, Dict[str, str]] = {}
    sources: set = set()
    resolved_metrics: List[models.Metric] = []

    # Execution-time and test-set metrics apply uniformly across the whole
    # run -- resolving them per requirement group (below) still works, since
    # every group's representative resolves the same config, but showing
    # that identical result under every requirement's own header would
    # duplicate each metric once per requirement instead of once for the
    # run. Those two sources pool into one requirement-less section instead;
    # "requirement" and "none" both keep their own entry, since neither is a
    # metric shared across groups -- "requirement" is genuinely specific to
    # its own requirement, and "none" is nothing resolved at all.
    pooled_test_ids: List[str] = []
    pooled_metrics: Dict[uuid.UUID, models.Metric] = {}
    judged_groups: List[Tuple[List[models.Metric], List[bool]]] = []

    for group in groups:
        group_test_ids = tests_by_group.get(group, [])
        representative = (
            db.query(models.Test).filter(models.Test.id == uuid.UUID(group_test_ids[0])).first()
        )
        if representative is None:
            metrics, source = [], "none"
        else:
            metrics, source = get_test_metrics(
                representative,
                db,
                organization_id=organization_id,
                user_id=user_id,
                test_set=test_set,
                test_configuration=test_config,
                return_source=True,
            )
        sources.add(source)
        resolved_metrics.extend(metrics)
        judged_groups.append(
            (metrics, [bool(is_multi_turn_by_test.get(t)) for t in group_test_ids])
        )

        keyed = _assign_metric_keys(metrics)

        # "none" keeps its own entry too, not just "requirement" -- it isn't
        # a metric that applies uniformly across the run, it is a group with
        # nothing resolved at all (e.g. a requirement carrying no metric of
        # its own). Pooling it would fold that requirement's name into the
        # pooled bucket's "Unassigned" label, and if some other group's
        # test_set/execution_time metric ends up in that same bucket, would
        # wrongly attach it to this group's tests too.
        if source in ("requirement", "none"):
            requirements_payload.append(
                {
                    "id": group,
                    "name": requirement_names.get(group, "Unassigned") if group else "Unassigned",
                    "metrics": [
                        {
                            "key": key,
                            "name": metric.name or metric.class_name,
                            "id": str(metric.id) if metric.id else None,
                            "ambiguous": ambiguous,
                        }
                        for key, metric, ambiguous in keyed
                    ],
                    "test_ids": group_test_ids,
                }
            )
        else:
            pooled_test_ids.extend(group_test_ids)
            for _, metric, _ in keyed:
                if metric.id:
                    pooled_metrics[metric.id] = metric

        expectations = _expectations_by_test(db, keyed, group_test_ids)
        for test_id in group_test_ids:
            per_test = _cell_keys_for_test(
                keyed, bool(is_multi_turn_by_test.get(test_id)), test_id, expectations.get(test_id)
            )
            if per_test:
                cell_keys[test_id] = per_test

    if pooled_test_ids:
        pooled_keyed = _assign_metric_keys(list(pooled_metrics.values()))
        requirements_payload.append(
            {
                "id": None,
                "name": "Unassigned",
                "metrics": [
                    {
                        "key": key,
                        "name": metric.name or metric.class_name,
                        "id": str(metric.id) if metric.id else None,
                        "ambiguous": ambiguous,
                    }
                    for key, metric, ambiguous in pooled_keyed
                ],
                "test_ids": pooled_test_ids,
            }
        )

    multi_turn_test_ids = [t for t in test_order if is_multi_turn_by_test.get(t)]
    if multi_turn_test_ids:
        requirements_payload.insert(0, _goal_group(multi_turn_test_ids))

    return {
        "source": sources.pop() if len(sources) == 1 else "mixed",
        "requirements": requirements_payload,
        "test_order": test_order,
        "cell_keys": cell_keys,
        "metric_backends": metric_backends(db, resolved_metrics),
        "has_multi_turn": bool(multi_turn_test_ids),
        "left_out": _left_out(judged_groups),
    }
