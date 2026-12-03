"""A test result's rows written before its spans arrive get their trace once the spans link.

SDK endpoints often send spans after the test result is stored. The rows then have no trace,
and their units no span row, until the incoming batch links the spans to the result.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from rhesis.telemetry.schemas import SpanKind, StatusCode

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricResultLevel, TestExecutionContext
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.metric_results import Subject, store_metric_results
from rhesis.backend.app.services.telemetry.linking_service import TraceLinkingService
from rhesis.backend.app.services.telemetry.span_storage import store_spans
from tests.backend.crud.test_metric_result_crud import make_test_result

ROOT, TOOL = "1" * 16, "a" * 16
UNITS = {
    "Refunds": {
        "is_successful": False,
        "target": "tool_call",
        "spans": [{"span_id": TOOL, "name": "issue_refund", "is_successful": False}],
    }
}
_ATTRS = TestExecutionContext.SpanAttributes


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
    )
    # Written before any span exists: no trace, and no span row for the unit.
    assert store_metric_results(test_db, subject, UNITS, {}) == 2
    return result


def _spans(result, project_id, trace_id):
    start = datetime.now(timezone.utc)
    context = {
        _ATTRS.TEST_RUN_ID: str(result.test_run_id),
        _ATTRS.TEST_ID: str(result.test_id),
    }
    return [
        OTELSpanCreate(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent,
            project_id=str(project_id),
            environment="development",
            span_name=name,
            span_kind=SpanKind.SERVER,
            start_time=start + timedelta(milliseconds=i),
            end_time=start + timedelta(milliseconds=i + 10),
            status_code=StatusCode.OK,
            attributes=context,
        )
        for i, (span_id, parent, name) in enumerate(
            [(ROOT, None, "function.chat"), (TOOL, ROOT, "function.issue_refund")]
        )
    ]


def _rows(test_db, result):
    test_db.expire_all()
    rows = test_db.query(models.MetricResult).filter_by(test_result_id=result.id).all()
    return {row.level: row for row in rows}


@pytest.mark.integration
class TestLateSpans:
    def test_the_incoming_batch_gives_the_rows_their_trace_and_span(
        self, test_db, test_organization, result
    ):
        trace_id = uuid4().hex
        stored = store_spans(
            test_db, _spans(result, result.project_id, trace_id), str(test_organization.id)
        )
        tool_row = next(span for span in stored if span.span_id == TOOL)

        linked = TraceLinkingService(test_db).link_traces_for_incoming_batch(
            spans=stored, organization_id=str(test_organization.id)
        )

        rows = _rows(test_db, result)
        assert linked == 2
        assert {row.trace_id for row in rows.values()} == {trace_id}
        assert rows[MetricResultLevel.UNIT.value].span_row_id == tool_row.id
        assert rows[MetricResultLevel.METRIC.value].span_row_id is None

    def test_rows_that_have_a_trace_keep_it(self, test_db, test_organization, result):
        test_db.query(models.MetricResult).filter_by(test_result_id=result.id).update(
            {"trace_id": "f" * 32}
        )
        stored = store_spans(
            test_db, _spans(result, result.project_id, uuid4().hex), str(test_organization.id)
        )

        TraceLinkingService(test_db).link_traces_for_incoming_batch(
            spans=stored, organization_id=str(test_organization.id)
        )

        assert {row.trace_id for row in _rows(test_db, result).values()} == {"f" * 32}
