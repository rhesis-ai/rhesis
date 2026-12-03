"""Store hand-built test results' metrics as metric_result rows, the one store.

A run writes the rows as it stores each result; a test that builds ``TestResult`` rows by
hand builds them with ``result_with_metrics`` and writes them with ``write_metric_rows`` or
``write_pending_metric_rows`` once the results are added.
"""

from datetime import datetime, timezone

from sqlalchemy import false, select
from sqlalchemy.orm import object_session

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.services.metric_results import Subject, store_metric_results

#: Results built by ``result_with_metrics`` whose rows aren't written yet, with their metrics.
#: Held strongly: once flushed, a session keeps only weak references to its objects.
_PENDING: dict = {}


def result_with_metrics(test_metrics=None, **columns) -> models.TestResult:
    """A ``TestResult`` whose ``test_metrics`` (``{"metrics": {...}}``) become its rows."""
    result = models.TestResult(**columns)
    _PENDING[id(result)] = (result, test_metrics)
    return result


def write_metric_rows(db, *results) -> None:
    db.flush()
    for result in results:
        _, metrics = _PENDING.pop(id(result), (result, None))
        store_test_metrics(db, result, metrics)


def write_pending_metric_rows(db) -> None:
    """``write_metric_rows`` for every result built by ``result_with_metrics`` and added to
    ``db``. Results a finished test left behind are dropped."""
    db.flush()
    for key, (result, _) in list(_PENDING.items()):
        if object_session(result) is None:
            del _PENDING[key]
    write_metric_rows(db, *[r for r, _ in list(_PENDING.values()) if object_session(r) is db])


def store_test_metrics(db, result, test_metrics) -> None:
    """Store a hand-built result's ``test_metrics`` (``{"metrics": {...}}``) as its rows. An
    entry without a stamped ``metric_id`` takes the metric of its name on the test's requirement,
    else the newest of that name: tests share a database, so a name alone can match several."""
    db.flush()
    subject = Subject(
        key=SubjectKey.for_test_result(result.id),
        organization_id=result.organization_id,
        project_id=result.project_id,
        occurred_at=result.created_at or datetime.now(timezone.utc),
        test_run_id=result.test_run_id,
    )
    metrics = (test_metrics or {}).get("metrics")
    store_metric_results(db, subject, metrics, _metric_ids(db, result, metrics), replace_all=True)


def _metric_ids(db, result, metrics) -> dict:
    test = db.get(models.Test, result.test_id) if result.test_id else None
    on_requirement = (
        models.Metric.id.in_(
            select(models.requirement_metric_association.c.metric_id).where(
                models.requirement_metric_association.c.requirement_id == test.requirement_id
            )
        )
        if test is not None and test.requirement_id
        else false()
    )
    ids = {}
    for name in metrics or {}:
        metric = (
            db.query(models.Metric)
            .filter(
                models.Metric.name == name,
                models.Metric.organization_id == result.organization_id,
                models.Metric.deleted_at.is_(None),
            )
            .order_by(on_requirement.desc(), models.Metric.created_at.desc())
            .first()
        )
        if metric is not None:
            ids[name] = metric.id
    return ids
