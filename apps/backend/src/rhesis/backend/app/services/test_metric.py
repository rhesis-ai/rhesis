"""The metrics that judge one test, and where each comes from, for its Evaluation tab."""

from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud import test_metric as test_metric_crud
from rhesis.backend.app.schemas.test import (
    MetricSourceKind,
    TestEvaluationMetric,
    attached_metric,
)
from rhesis.backend.app.services.metric_scope import MetricScopes, scope_kept
from rhesis.backend.app.utils.query_utils import QueryBuilder
from rhesis.backend.metrics.applicability import metric_needs


class _Entries:
    """Evaluation entries keyed by metric id, each source added once."""

    def __init__(self) -> None:
        self.by_id: Dict[str, Dict[str, Any]] = {}

    def add(
        self,
        metric: Any,
        kind: MetricSourceKind,
        source: Any = None,
        own: bool = False,
        subject: Any = None,
    ) -> None:
        entry = self.by_id.get(str(metric["id"]))
        if entry is None:
            needs = metric_needs(subject) if subject is not None else []
            entry = {"metric": metric, "sources": [], "own": own, "needs": needs}
            self.by_id[str(metric["id"])] = entry
        ref = {
            "kind": kind.value,
            "id": getattr(source, "id", None),
            "name": getattr(source, "name", None),
        }
        if ref not in entry["sources"]:
            entry["sources"].append(ref)


def _own_metric(metric: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A test's own metric in the read shape; None when it has no id yet."""
    if not metric.get("id"):
        return None
    return {
        "id": metric["id"],
        "name": metric.get("name") or metric.get("class_name") or "metric",
        "description": metric.get("description"),
        "backend": metric.get("backend"),
        "score_type": metric.get("score_type"),
    }


def _sets_holding(
    db: Session, test_id: UUID, organization_id: str, user_id: Optional[str]
) -> List[models.TestSet]:
    """The sets with the test that the reader may see, by name."""
    link = models.test_test_set_association
    return (
        QueryBuilder(db, models.TestSet)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_custom_filter(
            lambda q: q.join(link, link.c.test_set_id == models.TestSet.id).filter(
                link.c.test_id == test_id
            )
        )
        .with_sorting("name", "asc")
        .all()
    )


def evaluation_of_test(
    db: Session, test: models.Test, organization_id: str, user_id: Optional[str] = None
) -> List[TestEvaluationMetric]:
    """Every metric a run without picked metrics judges ``test`` with, and its sources: the
    project's defaults, each set holding it, its requirement, attached metrics and its own."""
    entries = _Entries()
    scopes = MetricScopes(db, organization_id, user_id)
    with scope_kept(db):
        for row in scopes.defaults(test.project_id):
            entries.add(attached_metric(row), MetricSourceKind.PROJECT, subject=row)
        for test_set in _sets_holding(db, test.id, organization_id, user_id):
            for row in MetricScopes(db, organization_id, user_id, test_set=test_set).set_metrics():
                entries.add(attached_metric(row), MetricSourceKind.TEST_SET, test_set, subject=row)
        requirement = test.requirement_id and db.get(models.Requirement, test.requirement_id)
        for row in scopes.requirement_metrics(test.requirement_id):
            entries.add(
                attached_metric(row), MetricSourceKind.REQUIREMENT, requirement, subject=row
            )
        for row in scopes.attached_metrics(test):
            entries.add(attached_metric(row), MetricSourceKind.TEST, test, subject=row)
    for metric in test.metrics or []:
        own = _own_metric(metric) if isinstance(metric, dict) else None
        if own is not None:
            entries.add(own, MetricSourceKind.TEST, test, own=True, subject=metric)
    return [TestEvaluationMetric.model_validate(e) for e in entries.by_id.values()]


def attached_ids_of(db: Session, data: Dict[str, Any], organization_id: Any) -> Optional[List]:
    """Take ``attached_metric_ids`` or ``attached_metrics`` (names) out of a test payload as
    metric ids; None when it names neither. Raises ValueError for a name no metric has."""
    ids = data.pop("attached_metric_ids", None)
    names = data.pop("attached_metrics", None)
    if names is None:
        return ids
    rows = (
        db.query(models.Metric.id, models.Metric.name)
        .filter(models.Metric.organization_id == organization_id, models.Metric.name.in_(names))
        .all()
    )
    by_name = {name: metric_id for metric_id, name in rows}
    missing = [name for name in names if name not in by_name]
    if missing:
        raise ValueError(f"No metric named {', '.join(repr(n) for n in missing)}")
    return [*(ids or []), *(by_name[name] for name in names)]


def save_attached_metrics(
    db: Session,
    test: models.Test,
    metric_ids: List[UUID],
    user_id: Any,
    organization_id: Any,
) -> None:
    """Replace the test's attached metrics and reload them."""
    test_metric_crud.set_attached_metrics(db, test, metric_ids, user_id, organization_id)
    db.flush()
    db.expire(test, ["attached_metrics"])
