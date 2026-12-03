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
      "applies": {test_id: [metric_ref, ...]},  # the metrics that judge each test
      "metric_backends": ["rhesis", "sdk"],  # distinct backends of metrics that need a model
      "has_multi_turn": bool,                # any test runs as a conversation
      "has_simulated": bool,                 # any test simulates
      "left_out": [{"id", "name", "reason"}],  # metrics that can judge none of the tests
    }

``test_ids`` is what scopes a metric row to its own requirement's columns: a
row spans every column in ``test_order``, so without it a row would claim
cells for tests belonging to some other requirement, and (when two
requirements carry a same-named metric) read that other requirement's
verdicts as its own.

``metric_backends``, ``has_multi_turn`` and ``has_simulated`` are what
``app/services/run_models.py`` reads to decide which models the run has to build.

A metric's ``key`` and ``metric_ref`` are its id, or its name when it has none (the
built-in goal row's key is ``BUILTIN_GOAL_ROW_KEY``). ``applies`` lists, per test, the refs of
the metrics that judge it; a metric missing from a test's list does not apply to it. Results
are matched to rows by metric id, so two metrics sharing a name stay apart.

Every conversation that simulates or has a goal also carries a Goal Achievement
verdict, whether or not any requirement lists that metric: Penelope scores it
when she runs, the default goal metric otherwise. It gets one built-in row of
its own, first in the plan and outside any requirement, spanning those tests --
a failed goal fails the whole test, so it must be visible even when every
requirement's metrics passed. A Goal Achievement metric a requirement does list
is never scored separately on a conversation, so its cells there are
not-applicable. A re-score scores the goal the same way, so it gets the row too.
"""

import uuid
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_run import get_ordered_tests_for_test_set
from rhesis.backend.app.models.test_run import TestRun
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
    metric_class,
    misfit_reason,
    stated_expectations,
)
from rhesis.sdk.metrics import Expectations

_EMPTY_PLAN: Dict[str, Any] = {
    "source": "none",
    "requirements": [],
    "test_order": [],
    "applies": {},
    "metric_backends": [],
    "has_multi_turn": False,
    "has_simulated": False,
    "left_out": [],
}


def metric_ref(metric: models.Metric) -> str:
    """A metric's identity in the plan: its id, else its name."""
    return str(metric.id) if metric.id else (metric.name or metric.class_name)


def _plan_metrics(metrics: List[models.Metric]) -> List[Dict[str, Any]]:
    names = [m.name or m.class_name for m in metrics]
    return [
        {
            "key": metric_ref(metric),
            "name": name,
            "id": str(metric.id) if metric.id else None,
            "ambiguous": names.count(name) > 1,
        }
        for metric, name in zip(metrics, names, strict=True)
    ]


def _is_penelope_metric(metric: models.Metric) -> bool:
    return metric.class_name in PENELOPE_EVALUATED_METRICS


def _goal_group(test_ids: List[str]) -> Dict[str, Any]:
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
        "test_ids": test_ids,
    }


def _expectations_by_test(
    db: Session, metrics: List[models.Metric], test_ids: List[str]
) -> Dict[str, Expectations]:
    """What each test expects, read only when one of the metrics depends on it."""
    if not any(getattr(metric_class(m), "REQUIRED_EXPECTATIONS", ()) for m in metrics):
        return {}
    tests = db.query(models.Test).filter(models.Test.id.in_([uuid.UUID(t) for t in test_ids]))
    # As the evaluation reads them.
    return {str(test.id): stated_expectations(test) for test in tests}


def applying_metrics(
    metrics: List[models.Metric],
    conversation: bool,
    expectations: Optional[Expectations] = None,
    goal_judged: bool = False,
) -> List[str]:
    """The refs of the metrics that judge one test. A metric that can't judge it is left
    out, as the evaluator leaves it out."""
    if not conversation:
        return [metric_ref(m) for m in applicable(metrics, expectations)]
    # A listed Goal Achievement metric is never scored on a conversation -- the goal is
    # judged once, by Penelope or the default goal metric -- so it reads through the
    # built-in row.
    others = applicable(
        [m for m in metrics if not _is_penelope_metric(m)], expectations, conversation=True
    )
    goal = [BUILTIN_GOAL_ROW_KEY] if goal_judged else []
    return [*goal, *(metric_ref(m) for m in others)]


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
            ref = metric_ref(metric)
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
    test_run: TestRun,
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
        return _build_metric_plan(db, test_run, test_set, organization_id, user_id)
    finally:
        if scope_before is None:
            db.info.pop("_scope", None)
        else:
            db.info["_scope"] = scope_before


def _goal_kinds(db: Session, test_ids: List[str]) -> Tuple[set, set]:
    """The tests that simulate, and those whose goal is judged: they simulate or have one."""
    rows = db.query(models.Test.id, models.Test.simulate, models.Test.goal).filter(
        models.Test.id.in_([uuid.UUID(t) for t in test_ids])
    )
    simulating, goal_judged = set(), set()
    for test_id, simulate, goal in rows:
        if simulate:
            simulating.add(str(test_id))
        if simulate or goal:
            goal_judged.add(str(test_id))
    return simulating, goal_judged


def _build_metric_plan(
    db: Session,
    test_run: TestRun,
    test_set: TestSet,
    organization_id: Optional[str],
    user_id: Optional[str],
) -> Dict[str, Any]:
    from rhesis.backend.app.services.run_config import only_test_ids
    from rhesis.backend.app.services.test_set import tagged_test_filter

    ordered = get_ordered_tests_for_test_set(
        db, test_set.id, organization_id, tagged_test_filter(test_run.run_config)
    )
    only = only_test_ids(test_run)
    if only is not None:
        ordered = [row for row in ordered if uuid.UUID(row[0]) in only]
    test_order = [test_id for test_id, _, _ in ordered]
    if not ordered:
        return {**_EMPTY_PLAN, "test_order": test_order}

    simulating, goal_judged = _goal_kinds(db, test_order)
    tests_by_group: Dict[Optional[str], List[str]] = {}
    is_conversation_by_test: Dict[str, bool] = {}
    for test_id, req_id, is_conversation in ordered:
        tests_by_group.setdefault(req_id, []).append(test_id)
        is_conversation_by_test[test_id] = is_conversation

    requirement_ids = sorted(g for g in tests_by_group if g is not None)
    groups: List[Optional[str]] = requirement_ids + ([None] if None in tests_by_group else [])
    requirement_names = _requirement_names(db, requirement_ids, organization_id)

    requirements_payload: List[Dict[str, Any]] = []
    applies: Dict[str, List[str]] = {}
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
                test_run=test_run,
                return_source=True,
            )
        sources.add(source)
        resolved_metrics.extend(metrics)
        judged_groups.append(
            (metrics, [bool(is_conversation_by_test.get(t)) for t in group_test_ids])
        )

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
                    "metrics": _plan_metrics(metrics),
                    "test_ids": group_test_ids,
                }
            )
        else:
            pooled_test_ids.extend(group_test_ids)
            for metric in metrics:
                if metric.id:
                    pooled_metrics[metric.id] = metric

        expectations = _expectations_by_test(db, metrics, group_test_ids)
        for test_id in group_test_ids:
            refs = applying_metrics(
                metrics,
                bool(is_conversation_by_test.get(test_id)),
                expectations.get(test_id),
                goal_judged=test_id in goal_judged,
            )
            if refs:
                applies[test_id] = refs

    if pooled_test_ids:
        requirements_payload.append(
            {
                "id": None,
                "name": "Unassigned",
                "metrics": _plan_metrics(list(pooled_metrics.values())),
                "test_ids": pooled_test_ids,
            }
        )

    conversation_test_ids = [t for t in test_order if is_conversation_by_test.get(t)]
    goal_test_ids = [t for t in conversation_test_ids if t in goal_judged]
    if goal_test_ids:
        requirements_payload.insert(0, _goal_group(goal_test_ids))

    return {
        "source": sources.pop() if len(sources) == 1 else "mixed",
        "requirements": requirements_payload,
        "test_order": test_order,
        "applies": applies,
        "metric_backends": metric_backends(db, resolved_metrics),
        "has_multi_turn": bool(conversation_test_ids),
        "has_simulated": bool(simulating),
        "left_out": _left_out(judged_groups),
    }
