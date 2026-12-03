"""Recording an evaluation on a span, and finding the trace's first root."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from rhesis.telemetry.schemas import SpanKind, StatusCode
from sqlalchemy import event, text

from rhesis.backend.app import models
from rhesis.backend.app.crud.telemetry import (
    NotFirstRootError,
    get_trace_by_id,
    mark_processed,
    require_first_root,
)
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.telemetry.span_storage import store_spans


def _store_trace(db, organization_id, project_id, span_count=1):
    trace_id = uuid4().hex
    start = datetime.now(timezone.utc)
    spans = [
        OTELSpanCreate(
            trace_id=trace_id,
            span_id=f"{i:016d}",
            parent_span_id=None if i == 0 else "0" * 16,
            project_id=project_id,
            environment="test",
            span_name="function.chat",
            span_kind=SpanKind.SERVER,
            start_time=start + timedelta(milliseconds=i),
            end_time=start + timedelta(milliseconds=i + 100),
            status_code=StatusCode.OK,
            attributes={},
        )
        for i in range(span_count)
    ]
    rows = store_spans(db, spans, organization_id)
    return trace_id, rows


def _rows(db, trace_id):
    db.expire_all()
    return db.query(models.Trace).filter(models.Trace.trace_id == trace_id).all()


@pytest.mark.integration
class TestMarkProcessed:
    def test_stamps_one_span(self, test_db, test_organization, db_project):
        trace_id, rows = _store_trace(test_db, str(test_organization.id), str(db_project.id), 2)
        processed_at = datetime(2025, 1, 15, 12, 0, 0, tzinfo=timezone.utc)

        mark_processed(test_db, rows[0], processed_at)

        by_id = {row.id: row for row in _rows(test_db, trace_id)}
        assert by_id[rows[0].id].trace_metrics_processed_at == processed_at
        assert by_id[rows[1].id].trace_metrics_processed_at is None

    def test_is_one_statement(self, test_db, test_organization, db_project):
        _, rows = _store_trace(test_db, str(test_organization.id), str(db_project.id))
        statements = []

        def record(conn, cursor, statement, *args):
            # The harness wraps each test in savepoints; tenant GUCs are not the write.
            if "set_config" not in statement and "SAVEPOINT" not in statement:
                statements.append(statement)

        engine = test_db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            mark_processed(test_db, rows[0])
        finally:
            event.remove(engine, "before_cursor_execute", record)

        assert len(statements) == 1, statements
        assert statements[0].lstrip().upper().startswith("UPDATE TRACE")


def _second_root(db, organization_id, project_id, trace_id, offset_ms):
    """A later turn's root span on the same trace."""
    start = datetime.now(timezone.utc) + timedelta(milliseconds=offset_ms)
    span = OTELSpanCreate(
        trace_id=trace_id,
        span_id=uuid4().hex[:16],
        parent_span_id=None,
        project_id=project_id,
        environment="test",
        span_name="function.chat",
        span_kind=SpanKind.SERVER,
        start_time=start,
        end_time=start + timedelta(milliseconds=100),
        status_code=StatusCode.OK,
        attributes={},
    )
    return store_spans(db, [span], organization_id)[0]


@pytest.mark.integration
class TestRequireFirstRoot:
    def test_refuses_a_later_root(self, test_db, test_organization, db_project):
        org, project = str(test_organization.id), str(db_project.id)
        trace_id, rows = _store_trace(test_db, org, project, 1)
        later_turn = _second_root(test_db, org, project, trace_id, 1000)

        require_first_root(test_db, rows[0])
        with pytest.raises(NotFirstRootError, match="not the first root"):
            require_first_root(test_db, later_turn)

    def test_refuses_a_child_span(self, test_db, test_organization, db_project):
        _, rows = _store_trace(test_db, str(test_organization.id), str(db_project.id), 2)

        with pytest.raises(ValueError, match="not the first root"):
            require_first_root(test_db, rows[1])


def _insert_org(db):
    org = uuid4()
    db.execute(
        text("INSERT INTO organization (id, name) VALUES (:o, :n)"), {"o": org, "n": f"o-{org}"}
    )
    return org


def _insert_project(db, org):
    project = uuid4()
    db.execute(
        text("INSERT INTO project (id, name, organization_id) VALUES (:p, :n, :o)"),
        {"p": project, "n": f"p-{project}", "o": org},
    )
    return project


def _insert_span(db, org, project, trace_id, parent=None):
    span = uuid4()
    db.execute(
        text(
            """
            INSERT INTO trace (id, trace_id, span_id, parent_span_id, project_id,
                organization_id, environment, span_name, span_kind, start_time, end_time,
                duration_ms, status_code, attributes, events, links, resource)
            VALUES (:id, :t, :s, :parent, :p, :o, 'production', 'function.x', 'INTERNAL',
                now(), now(), 1.0, 'OK', '{}', '[]', '[]', '{}')
            """
        ),
        {
            "id": span,
            "t": trace_id,
            "s": uuid4().hex[:16],
            "parent": parent,
            "p": project,
            "o": org,
        },
    )
    return span


@pytest.mark.integration
def test_a_trace_sorts_spans_that_start_together_by_id(admin_test_db):
    """now() is fixed for the transaction, so every span starts in the same instant and only
    the id orders them, as the first root is picked."""
    db = admin_test_db
    org = _insert_org(db)
    project = _insert_project(db, org)
    trace_id = uuid4().hex
    ids = [_insert_span(db, org, project, trace_id) for _ in range(4)]

    spans = get_trace_by_id(db, trace_id, str(project), str(org))

    assert [span.id for span in spans] == sorted(ids)
