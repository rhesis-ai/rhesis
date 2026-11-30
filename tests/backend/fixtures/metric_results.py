"""Write the metric_result rows a test result's ``test_metrics`` stands for.

A run writes them as it stores each result; a test that builds ``TestResult`` rows by hand
calls these so the views that read the table (v_metric_stats) see them.
"""

from datetime import datetime, timezone

from sqlalchemy import select

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.services.metric_results import Subject, store_metric_results


def write_metric_rows(db, *results) -> None:
    db.flush()
    for result in results:
        subject = Subject(
            key=SubjectKey.for_test_result(result.id),
            organization_id=result.organization_id,
            project_id=result.project_id,
            occurred_at=result.created_at or datetime.now(timezone.utc),
            test_run_id=result.test_run_id,
        )
        store_metric_results(db, subject, (result.test_metrics or {}).get("metrics"), {})


def write_pending_metric_rows(db) -> None:
    """``write_metric_rows`` for every stored test result that has no rows yet."""
    db.flush()
    written = select(models.MetricResult.test_result_id).where(
        models.MetricResult.test_result_id.isnot(None)
    )
    pending = (
        db.query(models.TestResult)
        .filter(models.TestResult.test_metrics.isnot(None), models.TestResult.id.notin_(written))
        .all()
    )
    write_metric_rows(db, *pending)
