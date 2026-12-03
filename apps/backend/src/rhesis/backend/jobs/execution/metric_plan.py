"""Snapshot which metrics apply to which tests, frozen at dispatch time.

Stored on ``test_run.attributes["metric_plan"]`` so the verdict grid's frame
(groups, metric rows, column count) is known before any test runs. A run dispatched
before plans existed falls back to one built from its results (``app/services/test_run.py``).

Lives under ``jobs/`` because the plan reads what evaluation reads: the scopes of
``app/services/metric_scope.py`` and the applicability rules of ``metrics/``.

Plan shape::

    {
      "source": "scopes" | "run" | "none",   # the shared scopes, the run's picks, nothing
      "requirements": [
        {"id", "name", "scope",
         "metrics": [{"key", "name", "id", "ambiguous", "scope"}], "test_ids": [...]}
      ],
      "test_order": [test_id, ...],          # every column, in grid order
      "applies": {test_id: [metric_ref, ...]},  # the metrics that judge each test
      "metric_backends": ["rhesis", "sdk"],  # distinct backends of metrics that need a model
      "has_multi_turn": bool,                # any test runs as a conversation
      "has_simulated": bool,                 # any test simulates
      "left_out": [{"id", "name", "reason"}],  # metrics that can judge none of the tests
    }

Each group holds the metrics of one scope (``MetricScope``) that judge some test: the run's
picks, the project's defaults, the set's, one requirement's, or the tests' own. Only a
requirement group has an ``id``. ``test_ids`` are the tests its metrics judge, so a row never
claims another requirement's columns. A test no metric judges goes under its requirement's
group, so it still shows in the grid.

A metric's ``key`` and ``metric_ref`` are its id, or its name when it has none. ``applies``
lists, per test, the refs of the metrics that judge it; a metric missing from a test's list
does not apply to it. Results are matched to rows by metric id, so two metrics sharing a
name stay apart. Plans written before scopes carry a ``builtin`` Goal Achievement row, read
by name (``app/services/test_run.py``).
"""

import uuid
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_run import get_ordered_tests_for_test_set
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.services.metric_scope import (
    SCOPE_LABELS,
    MetricScope,
    MetricScopes,
    scope_kept,
)
from rhesis.backend.app.services.run_models import metric_backends
from rhesis.backend.metrics.applicability import misfit_reason


class PlanSource(str, Enum):
    """Where a plan's metrics come from."""

    SCOPES = "scopes"
    RUN = "run"
    NONE = "none"


_EMPTY_PLAN: Dict[str, Any] = {
    "source": PlanSource.NONE.value,
    "requirements": [],
    "test_order": [],
    "applies": {},
    "metric_backends": [],
    "has_multi_turn": False,
    "has_simulated": False,
    "left_out": [],
}

#: Group order in the grid: shared scopes first, then requirements, then the tests' own.
_GROUP_ORDER = [
    MetricScope.RUN,
    MetricScope.PROJECT,
    MetricScope.TEST_SET,
    MetricScope.REQUIREMENT,
    MetricScope.TEST,
]


def metric_ref(metric: Any) -> str:
    """A metric's identity in the plan: its id, else its name."""
    metric_id = getattr(metric, "id", None)
    return str(metric_id) if metric_id else (metric.name or metric.class_name)


def _plan_metrics(metrics: List[Any], scope: MetricScope) -> List[Dict[str, Any]]:
    names = [m.name or m.class_name for m in metrics]
    return [
        {
            "key": metric_ref(metric),
            "name": name,
            "id": str(metric.id) if getattr(metric, "id", None) else None,
            "ambiguous": names.count(name) > 1,
            "scope": scope.value,
        }
        for metric, name in zip(metrics, names, strict=True)
    ]


def _left_out_reason(metric: Any, multi_turn: List[bool]) -> Optional[str]:
    """Why the metric judges none of tests of these kinds, each reason once; None when it
    judges one."""
    reasons = [misfit_reason(metric, multi) for multi in multi_turn]
    return None if None in reasons else " ".join(dict.fromkeys(reasons))


def _left_out(groups: List[Tuple[List[Any], List[bool]]]) -> List[Dict[str, Any]]:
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
    """Snapshot which metrics apply to which tests, frozen at dispatch. Runs inside the request
    that dispatches the run, so its session's scope is put back."""
    with scope_kept(db):
        return _build_metric_plan(db, test_run, test_set, organization_id, user_id)


def _ordered_tests(db: Session, test_run: TestRun, test_set: TestSet, organization_id) -> List:
    """The run's ``(test_id, requirement_id, is_conversation)`` rows, in grid order."""
    from rhesis.backend.app.services.run_config import only_test_ids
    from rhesis.backend.app.services.test_set import tagged_test_filter

    ordered = get_ordered_tests_for_test_set(
        db, test_set.id, organization_id, tagged_test_filter(test_run.run_config)
    )
    only = only_test_ids(test_run)
    if only is not None:
        ordered = [row for row in ordered if uuid.UUID(row[0]) in only]
    return ordered


def _group_payload(
    scope: MetricScope,
    requirement_id: Optional[str],
    group: Dict[str, Any],
    requirement_names: Dict[str, str],
) -> Dict[str, Any]:
    if scope is not MetricScope.REQUIREMENT:
        name = SCOPE_LABELS[scope]
    else:
        name = requirement_names.get(requirement_id, "Unassigned") if requirement_id else None
    return {
        "id": requirement_id if scope is MetricScope.REQUIREMENT else None,
        "name": name or "Unassigned",
        "scope": scope.value,
        "metrics": _plan_metrics(list(group["metrics"].values()), scope),
        "test_ids": group["test_ids"],
    }


class _Grid:
    """The plan's groups as tests are placed in them."""

    def __init__(self):
        self.groups: Dict[Tuple[MetricScope, Optional[str]], Dict[str, Any]] = {}
        self.applies: Dict[str, List[str]] = {}
        self.judging: Dict[str, Any] = {}
        # Project defaults run wherever they fit, so one that fits no test isn't reported.
        self.chosen: List[Tuple[List[Any], List[bool]]] = []

    def _group(self, scope: MetricScope, requirement_id: Optional[str]) -> Dict[str, Any]:
        return self.groups.setdefault((scope, requirement_id), {"metrics": {}, "test_ids": []})

    def place(self, test_id: str, requirement_id: Optional[str], conversation: bool, test, scopes):
        """Put the test under each group with a metric that judges it; one nothing judges
        goes under its requirement, so it still shows in the grid."""
        if test is None:
            self._group(MetricScope.REQUIREMENT, requirement_id)["test_ids"].append(test_id)
            return
        refs = []
        for s in scopes.applying(test, conversation):
            group = self._group(
                s.scope, requirement_id if s.scope is MetricScope.REQUIREMENT else None
            )
            group["metrics"].setdefault(s.ref, s.subject)
            if test_id not in group["test_ids"]:
                group["test_ids"].append(test_id)
            refs.append(s.ref)
            self.judging[s.ref] = s.subject
        if refs:
            self.applies[test_id] = refs
        else:
            self._group(MetricScope.REQUIREMENT, requirement_id)["test_ids"].append(test_id)
        shared = [s.subject for s in scopes.for_test(test) if s.scope is not MetricScope.PROJECT]
        if shared:
            self.chosen.append((shared, [conversation]))

    def payload(self, requirement_names: Dict[str, str]) -> List[Dict[str, Any]]:
        keys = sorted(
            self.groups, key=lambda k: (_GROUP_ORDER.index(k[0]), k[1] is None, k[1] or "")
        )
        return [
            _group_payload(scope, r, self.groups[(scope, r)], requirement_names)
            for scope, r in keys
        ]


def _build_metric_plan(
    db: Session,
    test_run: TestRun,
    test_set: TestSet,
    organization_id: Optional[str],
    user_id: Optional[str],
) -> Dict[str, Any]:
    ordered = _ordered_tests(db, test_run, test_set, organization_id)
    test_order = [test_id for test_id, _, _ in ordered]
    if not ordered:
        return {**_EMPTY_PLAN, "test_order": test_order}

    tests = {
        str(test.id): test
        for test in db.query(models.Test).filter(
            models.Test.id.in_([uuid.UUID(t) for t in test_order])
        )
    }
    scopes = MetricScopes(db, organization_id, user_id, test_set, test_run)
    grid = _Grid()
    for test_id, requirement_id, conversation in ordered:
        grid.place(test_id, requirement_id, conversation, tests.get(test_id), scopes)

    requirement_ids = sorted({r for _, r in grid.groups if r is not None})
    return {
        "source": (
            PlanSource.RUN
            if scopes.picked
            else PlanSource.SCOPES
            if grid.chosen
            else PlanSource.NONE
        ).value,
        "requirements": grid.payload(_requirement_names(db, requirement_ids, organization_id)),
        "test_order": test_order,
        "applies": grid.applies,
        "metric_backends": metric_backends(db, grid.judging.values()),
        "has_multi_turn": any(conversation for _, _, conversation in ordered),
        "has_simulated": any(test.simulate for test in tests.values()),
        "left_out": _left_out(grid.chosen),
    }
