"""How many statements and commits writing one play costs, pinned so a change can't quietly
add round trips back: a 1-turn play with 3 metrics, and a 3-turn conversation. Both cost the
same: every turn's spans are stored at once, and a new result needs nothing read back."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from rhesis.telemetry.schemas import OTELSpan, SpanKind, StatusCode
from sqlalchemy import event

from rhesis.backend.app import models
from rhesis.backend.app.services.invokers.tracing import (
    DeferredTraceData,
    create_endpoint_attributes,
    generate_span_id,
    generate_trace_id,
)
from rhesis.backend.jobs.execution.engine.persist import persist_result
from rhesis.backend.jobs.execution.engine.play import Play
from tests.backend.fixtures.outputs import conversation

_METRICS = {
    name: {"is_successful": True, "score": 1.0, "reason": "ok"}
    for name in ("Accuracy", "Relevance", "Tone")
}


def _turn(endpoint, organization_id, context, trace_id, turn):
    now = datetime.now(timezone.utc)
    attributes = create_endpoint_attributes(endpoint, {**context, "turn_index": turn})
    span = OTELSpan(
        trace_id=trace_id,
        span_id=generate_span_id(),
        parent_span_id=None,
        project_id=str(endpoint.project_id),
        environment="development",
        span_name="function.endpoint_rest_invoke",
        span_kind=SpanKind.CLIENT,
        start_time=now,
        end_time=now,
        status_code=StatusCode.OK,
        attributes=attributes,
        events=[],
        links=[],
        resource={},
    )
    return DeferredTraceData(
        otel_span=span,
        trace_id=trace_id,
        project_id=str(endpoint.project_id),
        organization_id=organization_id,
    )


def _count(db, write):
    statements, commits = [], []

    def record(conn, cursor, statement, *args):
        words = " ".join(statement.split()[:3]).split("(")[0]
        # The status id is cached after a worker's first result, so it depends on test order.
        if words.startswith(("SAVEPOINT", "RELEASE", "SELECT status.id")):
            return
        if "set_config" not in statement:
            statements.append(words)

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    event.listen(db, "after_commit", lambda session: commits.append(1))
    try:
        write()
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return statements, len(commits)


@pytest.fixture
def play_setup(test_db, test_organization, db_user, db_endpoint, db_test_run):
    test = models.Test(user_id=db_user.id, organization_id=test_organization.id)
    test_db.add(test)
    test_db.flush()
    test_db.commit()
    ctx = SimpleNamespace(
        organization_id=str(test_organization.id),
        user_id=str(db_user.id),
        project_id=str(db_endpoint.project_id),
        test_run=db_test_run,
        endpoint=db_endpoint,
        celery_task_id=None,
        planned_metrics={},
        left_out_known=set(),
    )
    return test_db, ctx, test, db_endpoint


def _play(play_setup, turns):
    db, ctx, test, endpoint = play_setup
    play = Play(str(test.id))
    context = {"test_run_id": str(ctx.test_run.id), "test_id": str(test.id), "repeat_index": 0}
    trace_id = generate_trace_id()
    traces = [_turn(endpoint, ctx.organization_id, context, trace_id, n) for n in range(turns)]
    output = conversation([(f"ask {n}", "hi") for n in range(turns)], trace_id=trace_id)
    with (
        patch("rhesis.backend.jobs.execution.engine.persist.signal_conversation_done"),
        patch(
            "rhesis.backend.app.services.telemetry.enrichment.service.EnrichmentService"
            ".dispatch_for_spans",
            return_value=(0, 0),
        ),
    ):
        statements, commits = _count(
            db, lambda: persist_result(ctx, play, test, output, dict(_METRICS), traces, db=db)
        )
    linked = {
        row.test_result_id
        for row in db.query(models.Trace.test_result_id).filter(models.Trace.trace_id == trace_id)
    }
    assert len(linked) == 1 and None not in linked
    rows = db.query(models.MetricResult.trace_id).filter(
        models.MetricResult.test_result_id == linked.pop()
    )
    assert {row.trace_id for row in rows} == {trace_id}
    return statements, commits


_STATEMENTS = [
    # Every turn's spans, under the trace's ingest lock, enriched, not committed alone.
    "SELECT pg_advisory_xact_lock",
    "SELECT trace.trace_id AS",
    "INSERT INTO trace_usage",
    "INSERT INTO trace",
    "WITH RECURSIVE spans",
    "SELECT trace.trace_id AS",
    "SELECT anon_1.trace_id AS",
    "SELECT DISTINCT trace_blobs.trace_id,",
    "INSERT INTO trace_usage",
    # The result, its spans linked, and its metric rows, committed with the spans.
    "INSERT INTO test_result",
    "UPDATE trace SET",
    "INSERT INTO metric_result",
]


@pytest.mark.unit
class TestPlayWriteCost:
    def test_one_turn_three_metrics(self, play_setup):
        statements, commits = _play(play_setup, 1)

        assert statements == _STATEMENTS
        assert commits == 2

    def test_three_turns_cost_the_same(self, play_setup):
        statements, commits = _play(play_setup, 3)

        assert statements == _STATEMENTS
        assert commits == 2


@pytest.mark.unit
def test_a_result_that_fails_to_save_leaves_no_spans(play_setup):
    """Spans and their result are stored together: a retried play's failed attempt must not
    leave its spans behind for the attempt that finishes."""
    db, ctx, test, endpoint = play_setup
    context = {"test_run_id": str(ctx.test_run.id), "test_id": str(test.id), "repeat_index": 0}
    trace_id = generate_trace_id()
    traces = [_turn(endpoint, ctx.organization_id, context, trace_id, 0)]
    output = conversation([("ask", "hi")], trace_id=trace_id)

    with (
        patch(
            "rhesis.backend.jobs.execution.executors.results.create_test_result_record",
            side_effect=RuntimeError("insert failed"),
        ),
        patch(
            "rhesis.backend.app.services.telemetry.enrichment.service.EnrichmentService"
            ".dispatch_for_spans",
            return_value=(0, 0),
        ),
        pytest.raises(RuntimeError),
    ):
        persist_result(ctx, Play(str(test.id)), test, output, {}, traces, db=db)

    assert db.query(models.Trace).filter(models.Trace.trace_id == trace_id).count() == 0
