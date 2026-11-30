"""A test result's rows written before its spans arrive get their trace once the spans link.

SDK endpoints often send spans after the test result is stored. The rows then have no trace,
and their units no span row, until the incoming batch links the spans to the result.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from rhesis.telemetry.schemas import SpanKind, StatusCode
from sqlalchemy import text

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
        _ATTRS.TEST_CONFIGURATION_ID: str(result.test_configuration_id),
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


@pytest.mark.integration
def test_the_reconcile_pass_fills_what_linking_missed(admin_test_db):
    """As a role that bypasses RLS: the same trace and span ids in another project never
    resolve, and only rows without a trace change."""
    from rhesis.backend.alembic.utils.metric_result_backfill import backfill_scope

    db = admin_test_db
    org, mine, theirs, result = uuid4(), uuid4(), uuid4(), uuid4()
    trace_id = uuid4().hex
    db.execute(
        text("INSERT INTO organization (id, name) VALUES (:o, :n)"), {"o": org, "n": str(org)}
    )
    for project in (mine, theirs):
        db.execute(
            text("INSERT INTO project (id, name, organization_id) VALUES (:p, 'p', :o)"),
            {"p": project, "o": org},
        )
    db.execute(
        text("INSERT INTO test_result (id, organization_id, project_id) VALUES (:r, :o, :p)"),
        {"r": result, "o": org, "p": mine},
    )
    spans = {}
    for project, linked_to in ((theirs, None), (mine, result)):
        for span_id, parent in ((ROOT, None), (TOOL, ROOT)):
            row_id = uuid4()
            spans[(project, span_id)] = row_id
            db.execute(
                text(
                    """
                    INSERT INTO trace (id, trace_id, span_id, parent_span_id, project_id,
                        organization_id, test_result_id, environment, span_name, span_kind,
                        start_time, end_time, duration_ms, status_code, attributes, events,
                        links, resource)
                    VALUES (:id, :t, :s, :parent, :p, :o, :r, 'development', 'function.x',
                        'INTERNAL', now(), now(), 1.0, 'OK', '{}', '[]', '[]', '{}')
                    """
                ),
                {
                    "id": row_id,
                    "t": trace_id,
                    "s": span_id,
                    "parent": parent,
                    "p": project,
                    "o": org,
                    "r": linked_to,
                },
            )
    for level, unit_span, index in (("metric", None, None), ("unit", TOOL, 0)):
        db.execute(
            text(
                """
                INSERT INTO metric_result (organization_id, project_id, source, level,
                    metric_name, test_result_id, unit_span_id, unit_index, occurred_at)
                VALUES (:o, :p, 'test', :level, 'Refunds', :r, :u, :i, now())
                """
            ),
            {"o": org, "p": mine, "level": level, "r": result, "u": unit_span, "i": index},
        )

    filled = backfill_scope(db.connection(), str(org), str(mine))

    rows = dict(
        db.execute(
            text("SELECT level, span_row_id FROM metric_result WHERE test_result_id = :r"),
            {"r": result},
        ).all()
    )
    traces = (
        db.execute(
            text("SELECT DISTINCT trace_id FROM metric_result WHERE test_result_id = :r"),
            {"r": result},
        )
        .scalars()
        .all()
    )
    assert filled == 3
    assert traces == [trace_id]
    assert rows["unit"] == spans[(mine, TOOL)] != spans[(theirs, TOOL)]
    assert rows["metric"] is None
