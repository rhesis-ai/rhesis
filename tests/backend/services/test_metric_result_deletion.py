"""Stored results of a deleted run, result or test stop counting, in insights and on traces."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import SubjectKey, results_for_trace
from rhesis.backend.app.services.metric_results import Subject, store_metric_results
from rhesis.backend.app.utils.crud_utils import bulk_delete_by_ids, delete_item
from tests.backend.crud.test_metric_result_crud import make_test_result

TRACE = "e" * 32
UNITS = {
    "Refunds": {
        "is_successful": False,
        "target": "tool_call",
        "spans": [{"span_id": "a" * 16, "name": "issue_refund", "is_successful": False}],
    }
}


@pytest.fixture
def result(test_db, test_organization, db_project, db_user, db_status, db_endpoint):
    result = make_test_result(
        test_db, test_organization.id, db_project.id, db_user.id, db_status.id, db_endpoint.id
    )
    subject = Subject(
        key=SubjectKey.for_test_result(result.id),
        organization_id=result.organization_id,
        project_id=result.project_id,
        occurred_at=datetime.now(timezone.utc),
        test_run_id=result.test_run_id,
        trace_id=TRACE,
    )
    assert store_metric_results(test_db, subject, UNITS, {}) == 2
    test_db.flush()
    return result


def _counted(test_db, result) -> dict:
    """How many of the result's rows each reader still counts."""
    units = test_db.execute(
        text("SELECT count(*) FROM v_metric_unit_stats WHERE test_result_id = :r"),
        {"r": result.id},
    ).scalar()
    metrics = test_db.execute(
        text("SELECT count(*) FROM v_metric_stats WHERE test_result_id = :r"),
        {"r": result.id},
    ).scalar()
    on_trace = len(results_for_trace(test_db, result.project_id, TRACE))
    return {"units": units, "metrics": metrics, "trace": on_trace}


@pytest.mark.integration
class TestDeletion:
    def test_live_results_count_everywhere(self, test_db, result):
        assert _counted(test_db, result) == {"units": 1, "metrics": 1, "trace": 2}

    def test_deleting_the_run_takes_its_rows(self, test_db, result):
        delete_item(test_db, models.TestRun, result.test_run_id, str(result.organization_id))
        test_db.expire_all()

        assert _counted(test_db, result) == {"units": 0, "metrics": 0, "trace": 0}
        rows = test_db.query(models.MetricResult).filter_by(test_result_id=result.id).all()
        assert rows == [] or all(row.deleted_at is not None for row in rows)

    def test_a_bulk_run_deletion_takes_them_too(self, test_db, result, db_user):
        bulk_delete_by_ids(
            test_db, models.TestRun, [result.test_run_id], str(result.organization_id)
        )
        test_db.expire_all()

        assert _counted(test_db, result) == {"units": 0, "metrics": 0, "trace": 0}

    def test_a_deleted_test_stops_its_results_counting(self, test_db, result):
        delete_item(test_db, models.Test, result.test_id, str(result.organization_id))
        test_db.expire_all()

        assert _counted(test_db, result) == {"units": 0, "metrics": 0, "trace": 0}

    def test_restoring_the_run_brings_them_back(self, test_db, result):
        from rhesis.backend.app.utils.crud_utils import restore_item

        delete_item(test_db, models.TestRun, result.test_run_id, str(result.organization_id))
        restore_item(test_db, models.TestRun, result.test_run_id, str(result.organization_id))
        test_db.expire_all()

        assert _counted(test_db, result) == {"units": 1, "metrics": 1, "trace": 2}


@pytest.mark.integration
def test_a_production_unit_without_a_stored_span_goes_with_its_trace(
    test_db, test_organization, db_project
):
    from tests.backend.services.test_metric_results import _store_trace

    trace_id, (root, _) = _store_trace(test_db, str(test_organization.id), str(db_project.id))
    from rhesis.backend.app.services.metric_results import store_trace_rows

    unknown = {"span_id": uuid4().hex[:16], "is_successful": True}
    store_trace_rows(
        test_db, root, root.span_id, {"m": {"is_successful": True, "spans": [unknown]}}, []
    )

    test_db.delete(root)
    test_db.flush()

    assert test_db.query(models.MetricResult).filter_by(trace_id=trace_id).all() == []
