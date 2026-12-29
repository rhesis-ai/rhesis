"""The metrics that judge a test: every scope's, together.

A test is judged by its project's default metrics, its requirement's, its set's, the project
metrics attached to it and its own, de-duplicated by id. A run that picked metrics replaces
the first three with its picks; attached and own metrics still run, as they belong to the
test. Each metric keeps one scope (``_PRECEDENCE``), so a plan can say why it ran.
"""

import logging
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, Iterable, Iterator, List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from rhesis.backend.app.models.metric import Metric
from rhesis.backend.app.services.run_config import RunConfigKey
from rhesis.backend.app.services.run_metrics import apply_run_targets, run_targets
from rhesis.backend.app.utils.query_utils import include

logger = logging.getLogger(__name__)


class MetricScope(str, Enum):
    """Where a metric that judges a test comes from."""

    PROJECT = "project"
    TEST_SET = "test_set"
    REQUIREMENT = "requirement"
    RUN = "run"
    TEST = "test"


#: How the grid names each shared scope's group; a requirement's is named after it.
SCOPE_LABELS = {
    MetricScope.RUN: "Picked for this run",
    MetricScope.PROJECT: "Project defaults",
    MetricScope.TEST_SET: "Test set",
    MetricScope.TEST: "Test metrics",
}

#: The scope a metric keeps when several reach one test, first wins. A test's own metric wins,
#: as its settings are the test's; otherwise a metric the whole run shares is shown once, in
#: its shared group, rather than again under each requirement that lists it.
_PRECEDENCE = [
    MetricScope.TEST,
    MetricScope.RUN,
    MetricScope.TEST_SET,
    MetricScope.PROJECT,
    MetricScope.REQUIREMENT,
]


@dataclass(frozen=True)
class ScopedMetric:
    """One metric judging a test: a metric row, or one of the test's own metrics."""

    scope: MetricScope
    row: Optional[Metric] = None
    test_metric: Optional[Dict[str, Any]] = None
    #: The test metric's ``MetricConfig``, before its judge model is resolved.
    test_config: Any = None

    @property
    def ref(self) -> str:
        """The metric's id, as plans and results key on it."""
        if self.row is not None:
            return str(self.row.id)
        # The validated config carries the id TestMetric fills in when the stored dict has none.
        return str(getattr(self.test_config, "id", None) or (self.test_metric or {}).get("id"))

    @property
    def name(self) -> str:
        if self.row is not None:
            return self.row.name or self.row.class_name
        metric = self.test_metric or {}
        return metric.get("name") or metric.get("class_name") or "metric"

    @property
    def subject(self) -> Any:
        """What applicability and backend checks read: the row, or the test metric's config."""
        return self.row if self.row is not None else self.test_config

    def config(self, db: Session, organization_id: Optional[str]) -> Any:
        """The ``MetricConfig`` the evaluator builds the metric from."""
        from rhesis.backend.metrics.metric_config import (
            config_of_test_metric,
            metric_model_to_config,
        )

        if self.row is not None:
            return metric_model_to_config(self.row)
        return config_of_test_metric(self.test_metric, db, organization_id)


def _uuid(value: Any) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        logger.warning(f"Run metric id {value!r} is not a UUID; left out")
        return None


def _test_metric_config(metric: Any) -> Any:
    """A test's own metric as a ``MetricConfig``; None, logged, when it isn't valid."""
    from pydantic import ValidationError

    from rhesis.sdk.spec import TestMetric

    try:
        return TestMetric.model_validate(metric).to_metric_config()
    except ValidationError as e:
        logger.warning(f"Test metric {metric!r} left out: {e}")
        return None


@contextmanager
def scope_kept(db: Session) -> Iterator[None]:
    """Put the session's scope back after resolving metrics, which binds each test's project.
    For a request's session: a bound project would filter every later query on it."""
    from rhesis.backend.app.database import bind_scope_to_session

    before = db.info.get("_scope")
    try:
        yield
    finally:
        if before is None:
            db.info.pop("_scope", None)
        elif db.info.get("_scope") != before:
            bind_scope_to_session(
                db,
                str(before.organization_id or ""),
                str(before.user_id or ""),
                str(before.project_id or ""),
            )


def _valid(rows: Iterable[Metric]) -> List[Metric]:
    return [row for row in rows if row.class_name]


class MetricScopes:
    """Resolves the metrics of each test of one run (or one test), loading each scope once."""

    def __init__(
        self,
        db: Session,
        organization_id: Optional[str],
        user_id: Optional[str] = None,
        test_set: Any = None,
        test_run: Any = None,
        picked: Optional[List[Metric]] = None,
    ):
        """``picked`` stands in for the run's picks before there is a run (preflight)."""
        self.db = db
        self.organization_id = organization_id
        self.user_id = user_id
        self.test_set = test_set
        self.test_run = test_run
        self._bound: Any = ...
        self._configs: Dict[str, Any] = {}
        self._picked: Optional[List[Metric]] = _valid(picked) if picked else None
        self._set_metrics: Optional[List[Metric]] = None
        self._by_requirement: Dict[Any, List[Metric]] = {}
        self._defaults_by_project: Dict[Any, List[Metric]] = {}
        self._attached: Dict[Any, List[Metric]] = {}

    def _query(self):
        # Loaded with what building a metric's config reads.
        return self.db.query(Metric).options(include(Metric.backend_type), include(Metric.model))

    @property
    def picked(self) -> Optional[List[Metric]]:
        """The run's picked metrics, or None when it picked none."""
        if self._picked is None and self.test_run is not None:
            entries = (self.test_run.run_config or {}).get(RunConfigKey.METRICS.value) or []
            ids = [i for i in (_uuid(e.get("id")) for e in entries) if i is not None]
            if ids:
                rows = _valid(self._query().filter(Metric.id.in_(ids)).all())
                # The run's own targets, read by its plan and its evaluation alike.
                apply_run_targets(rows, run_targets(entries))
                self._picked = rows
        return self._picked or None

    def set_metrics(self) -> List[Metric]:
        if self._set_metrics is None:
            self._set_metrics = (
                _valid(self._query().filter(Metric.test_sets.any(id=self.test_set.id)).all())
                if self.test_set is not None
                else []
            )
        return self._set_metrics

    def requirement_metrics(self, requirement_id: Any) -> List[Metric]:
        if not requirement_id:
            return []
        if requirement_id not in self._by_requirement:
            self._by_requirement[requirement_id] = _valid(
                self._query().filter(Metric.requirements.any(id=requirement_id)).all()
            )
        return self._by_requirement[requirement_id]

    def load_requirement_metrics(self, tests: Iterable[Any]) -> None:
        """What ``requirement_metrics`` returns for each of ``tests``, in one query per
        project instead of one per requirement."""
        from rhesis.backend.app.models.metric import requirement_metric_association as link

        wanted: Dict[Any, set] = {}
        for test in tests:
            requirement_id = getattr(test, "requirement_id", None)
            if requirement_id and requirement_id not in self._by_requirement:
                wanted.setdefault(self._project_of(test), set()).add(requirement_id)
        for project_id, ids in wanted.items():
            self._bind(project_id)
            found: Dict[Any, List[Metric]] = {requirement_id: [] for requirement_id in ids}
            rows = (
                self._query()
                .join(link, link.c.metric_id == Metric.id)
                .filter(link.c.requirement_id.in_(ids))
                .add_columns(link.c.requirement_id)
            )
            for metric, requirement_id in rows:
                found[requirement_id].append(metric)
            for requirement_id, metrics in found.items():
                self._by_requirement[requirement_id] = _valid(metrics)

    def attached_metrics(self, test: Any) -> List[Metric]:
        """The project metrics attached to ``test``."""
        test_id = getattr(test, "id", None)
        if not test_id:
            return []
        if test_id not in self._attached:
            self.load_attached_metrics([test])
        return self._attached.get(test_id, [])

    def load_attached_metrics(self, tests: Iterable[Any]) -> None:
        """What ``attached_metrics`` returns for each of ``tests``, in one query per project."""
        from rhesis.backend.app.models.test import test_metric_association as link

        wanted: Dict[Any, set] = {}
        for test in tests:
            test_id = getattr(test, "id", None)
            if test_id and test_id not in self._attached:
                wanted.setdefault(self._project_of(test), set()).add(test_id)
        for project_id, ids in wanted.items():
            self._bind(project_id)
            found: Dict[Any, List[Metric]] = {test_id: [] for test_id in ids}
            rows = (
                self._query()
                .join(link, link.c.metric_id == Metric.id)
                .filter(link.c.test_id.in_(ids))
                .add_columns(link.c.test_id)
            )
            for metric, test_id in rows:
                found[test_id].append(metric)
            for test_id, metrics in found.items():
                self._attached[test_id] = _valid(metrics)

    def defaults(self, project_id: Any) -> List[Metric]:
        """The project's default metrics: its own, and the organization's."""
        if project_id not in self._defaults_by_project:
            query = self._query().filter(Metric.project_default.is_(True))
            if self.organization_id:
                query = query.filter(Metric.organization_id == self.organization_id)
            projects = [Metric.project_id.is_(None)]
            if project_id:
                projects.append(Metric.project_id == project_id)
            self._defaults_by_project[project_id] = _valid(query.filter(or_(*projects)).all())
        return self._defaults_by_project[project_id]

    def _project_of(self, test: Any) -> Any:
        return getattr(test, "project_id", None) or getattr(self.test_run, "project_id", None)

    def _bind(self, project_id: Any) -> None:
        """Bind the test's scope, so its project's metric rows are visible under RLS."""
        if project_id == self._bound or not (self.organization_id or self.user_id or project_id):
            return
        from rhesis.backend.app.database import bind_scope_to_session

        bind_scope_to_session(
            self.db, self.organization_id or "", self.user_id or "", str(project_id or "")
        )
        self._bound = project_id

    def for_test(self, test: Any) -> List[ScopedMetric]:
        """Every metric that judges ``test``, once each, with the scope it keeps."""
        self._bind(self._project_of(test))
        found: Dict[str, ScopedMetric] = {}

        def add(scoped: ScopedMetric) -> None:
            known = found.get(scoped.ref)
            if known is None or _PRECEDENCE.index(scoped.scope) < _PRECEDENCE.index(known.scope):
                found[scoped.ref] = scoped

        picked = self.picked
        if picked is not None:
            for row in picked:
                add(ScopedMetric(MetricScope.RUN, row=row))
        else:
            for row in self.defaults(self._project_of(test)):
                add(ScopedMetric(MetricScope.PROJECT, row=row))
            for row in self.set_metrics():
                add(ScopedMetric(MetricScope.TEST_SET, row=row))
            for row in self.requirement_metrics(getattr(test, "requirement_id", None)):
                add(ScopedMetric(MetricScope.REQUIREMENT, row=row))
        for row in self.attached_metrics(test):
            add(ScopedMetric(MetricScope.TEST, row=row))
        for metric in getattr(test, "metrics", None) or []:
            config = _test_metric_config(metric)
            if config is not None:
                add(ScopedMetric(MetricScope.TEST, test_metric=metric, test_config=config))
        return list(found.values())

    def applying(
        self, test: Any, scoped: Optional[List[ScopedMetric]] = None
    ) -> List[ScopedMetric]:
        """The metrics of ``for_test`` (or ``scoped``, its result) that can judge ``test``,
        as the evaluator picks them."""
        from rhesis.backend.metrics.applicability import applicable, stated_expectations

        scoped = self.for_test(test) if scoped is None else scoped
        fit = {
            id(subject)
            for subject in applicable([s.subject for s in scoped], stated_expectations(test))
        }
        return [s for s in scoped if id(s.subject) in fit]

    def configs(self, test: Any, scoped: Optional[List[ScopedMetric]] = None) -> List[Any]:
        """The ``MetricConfig`` of each metric that judges ``test`` (``scoped``, when
        ``for_test`` already ran); a row's is built once per run. One that can't be built is
        logged and left out, so the others still run."""
        configs = []
        for one in self.for_test(test) if scoped is None else scoped:
            config = self._configs.get(one.ref) if one.row is not None else None
            if config is None:
                try:
                    config = one.config(self.db, self.organization_id)
                except Exception as e:
                    logger.warning(f"Metric {one.name} ({one.ref}) left out: {e}")
                    continue
                if one.row is not None:
                    self._configs[one.ref] = config
            configs.append(config)
        return configs


def set_metric_rows(db: Session, organization_id: Optional[str], test_set: Any) -> List[Metric]:
    """The metric rows a run of ``test_set`` without picks judges with: the project's
    defaults, the set's, its tests' requirements' and the ones attached to its tests, once
    each. Tests' own metrics are not rows, so they aren't here."""
    from rhesis.backend.app.crud.metric import get_test_set_requirement_metrics
    from rhesis.backend.app.crud.test_metric import get_test_set_attached_metrics

    scopes = MetricScopes(db, organization_id, test_set=test_set)
    rows = [
        *scopes.defaults(getattr(test_set, "project_id", None)),
        *scopes.set_metrics(),
        *_valid(get_test_set_requirement_metrics(db, test_set.id)),
        *_valid(get_test_set_attached_metrics(db, test_set.id)),
    ]
    unique: Dict[Any, Metric] = {}
    for row in rows:
        unique.setdefault(row.id, row)
    return list(unique.values())


def metrics_of_test(
    test: Any,
    db: Session,
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
    test_set: Any = None,
    test_run: Any = None,
) -> List[Any]:
    """The ``MetricConfig`` of each metric that judges one test."""
    return MetricScopes(db, organization_id, user_id, test_set, test_run).configs(test)
