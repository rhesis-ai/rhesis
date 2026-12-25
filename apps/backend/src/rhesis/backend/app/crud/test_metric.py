"""Project metrics attached to one test (``test_metric``)."""

from typing import Dict, Iterable, List
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.utils.crud_utils import get_item
from rhesis.backend.app.utils.query_utils import include

_link = models.test_metric_association


def _test_or_raise(db: Session, test_id: UUID, organization_id: UUID) -> models.Test:
    test = get_item(db, models.Test, test_id, organization_id)
    if not test:
        raise ValueError(f"Test with id {test_id} not found or not accessible")
    return test


def _metric_or_raise(db: Session, metric_id: UUID, organization_id: UUID) -> models.Metric:
    metric = get_item(db, models.Metric, metric_id, organization_id)
    if not metric:
        raise ValueError(f"Metric with id {metric_id} not found or not accessible")
    return metric


def attached_metric_ids(db: Session, test_id: UUID) -> List[UUID]:
    rows = db.query(_link.c.metric_id).filter(_link.c.test_id == test_id).all()
    return [row[0] for row in rows]


def get_attached_metrics(db: Session, test_id: UUID) -> List[models.Metric]:
    """The test's attached metrics, by name."""
    return (
        db.query(models.Metric)
        .options(include(models.Metric.backend_type), include(models.Metric.metric_type))
        .join(_link, _link.c.metric_id == models.Metric.id)
        .filter(_link.c.test_id == test_id)
        .order_by(models.Metric.name)
        .all()
    )


def attached_by_test(db: Session, test_ids: Iterable[UUID]) -> Dict[UUID, List[UUID]]:
    """``{test_id: [metric_id, ...]}`` for the tests among ``test_ids`` with attached metrics."""
    ids = list(test_ids)
    if not ids:
        return {}
    found: Dict[UUID, List[UUID]] = {}
    for test_id, metric_id in db.query(_link.c.test_id, _link.c.metric_id).filter(
        _link.c.test_id.in_(ids)
    ):
        found.setdefault(test_id, []).append(metric_id)
    return found


def _insert(db: Session, test: models.Test, metric_id: UUID, user_id: UUID) -> None:
    db.execute(
        _link.insert().values(
            test_id=test.id,
            metric_id=metric_id,
            user_id=user_id,
            organization_id=test.organization_id,
            project_id=test.project_id,
        )
    )


def attach_metric(
    db: Session, test_id: UUID, metric_id: UUID, user_id: UUID, organization_id: UUID
) -> bool:
    """Attach a metric to a test. False when it was already attached."""
    test = _test_or_raise(db, test_id, organization_id)
    _metric_or_raise(db, metric_id, organization_id)
    if metric_id in attached_metric_ids(db, test.id):
        return False
    _insert(db, test, metric_id, user_id)
    return True


def detach_metric(db: Session, test_id: UUID, metric_id: UUID, organization_id: UUID) -> bool:
    """Detach a metric from a test. False when it wasn't attached."""
    test = _test_or_raise(db, test_id, organization_id)
    removed = db.execute(
        _link.delete()
        .where(_link.c.test_id == test.id, _link.c.metric_id == metric_id)
        .returning(_link.c.metric_id)
    ).all()
    return bool(removed)


def set_attached_metrics(
    db: Session,
    test: models.Test,
    metric_ids: Iterable[UUID],
    user_id: UUID,
    organization_id: UUID,
    skip_missing: bool = False,
) -> None:
    """Replace the test's attached metrics with ``metric_ids``. A metric that isn't found
    raises, or is left out with ``skip_missing`` (a copy into a project that can't see it)."""
    wanted = []
    for metric_id in dict.fromkeys(metric_ids):
        if skip_missing and not get_item(db, models.Metric, metric_id, organization_id):
            continue
        _metric_or_raise(db, metric_id, organization_id)
        wanted.append(metric_id)
    current = set(attached_metric_ids(db, test.id))
    gone = [m for m in current if m not in wanted]
    if gone:
        db.execute(_link.delete().where(_link.c.test_id == test.id, _link.c.metric_id.in_(gone)))
    for metric_id in wanted:
        if metric_id not in current:
            _insert(db, test, metric_id, user_id)
