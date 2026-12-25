"""A production re-score through the real turn evaluations and write path with real commits:
the token limit partway through a trace loses no stored result, and the job counts each trace
once per metric, by what the metric came to."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.services.telemetry import evaluation_results
from rhesis.backend.jobs.telemetry.evaluate import (
    CONVERSATION_INPUT_KEY,
    CONVERSATION_OUTPUT_KEY,
)
from rhesis.backend.jobs.telemetry.rescore import TraceOutcome, rescore_trace, rescore_traces
from rhesis.backend.metrics.result_builder import MetricResultBuilder
from tests.backend.fixtures.database import AdminSessionLocal

pytestmark = pytest.mark.integration

NAME = "Relevance"
JOBS = "rhesis.backend.jobs.telemetry"


def _insert_root(admin, org_id, project_id, trace_id, offset, conversation_id):
    start = datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(seconds=offset)
    attributes = {CONVERSATION_INPUT_KEY: "hi", CONVERSATION_OUTPUT_KEY: "hello"}
    return admin.execute(
        sa.text(
            """
            INSERT INTO trace (
                trace_id, span_id, parent_span_id, project_id, organization_id, environment,
                span_name, span_kind, start_time, end_time, duration_ms, status_code,
                attributes, events, links, resource, conversation_id
            )
            VALUES (
                :trace_id, :span_id, NULL, CAST(:project AS uuid), CAST(:org AS uuid),
                'production', 'function.chat', 'INTERNAL', :start, :end, 1.0, 'OK',
                CAST(:attributes AS jsonb), '[]', '[]', '{}', :conversation
            )
            RETURNING id
            """
        ),
        {
            "trace_id": trace_id,
            "span_id": uuid.uuid4().hex[:16],
            "project": project_id,
            "org": org_id,
            "start": start,
            "end": start + timedelta(milliseconds=1),
            "attributes": json.dumps(attributes),
            "conversation": conversation_id,
        },
    ).scalar()


@pytest.fixture
def conversation(real_commit_test_db):
    """A committed org, project with one turn metric, and a two-turn conversation."""
    admin = AdminSessionLocal()
    try:
        org = models.Organization(name=f"rescore-limit-{uuid.uuid4().hex[:8]}")
        admin.add(org)
        admin.flush()
        project = models.Project(name="rescore", organization_id=org.id)
        admin.add(project)
        admin.flush()
        metric = models.Metric(
            name=NAME,
            class_name="NumericJudge",
            evaluation_prompt="Is it relevant?",
            score_type="numeric",
            threshold=0.5,
            config={"target": {"on": "turn"}},
            organization_id=org.id,
            project_id=project.id,
        )
        admin.add(metric)
        admin.flush()
        project.attributes = {"trace_metrics": {"metric_ids": [str(metric.id)]}}
        org_id, project_id, metric_id = str(org.id), str(project.id), str(metric.id)
        trace_id = uuid.uuid4().hex
        conversation_id = str(uuid.uuid4())
        roots = [
            _insert_root(admin, org_id, project_id, trace_id, offset, conversation_id)
            for offset in (0, 10)
        ]
        admin.commit()
    finally:
        admin.close()
    real_commit_test_db.info["_owned_org_ids"].append(org_id)
    return org_id, project_id, metric_id, trace_id, roots


def _old_result(org_id, project_id, metric_id, span_row_id):
    db = SessionLocal()
    try:
        bind_scope_to_session(db, org_id, "", project_id)
        span = db.get(models.Trace, span_row_id)
        db.commit()
        results = {
            "execution_time": 1.0,
            "metrics": {NAME: {"is_successful": True, "score": 0.9, "metric_id": metric_id}},
        }
        evaluation_results.record_turn_results(db, span, results, [])
    finally:
        db.close()


def _stored(span_row_id):
    admin = AdminSessionLocal()
    try:
        metrics = admin.execute(
            sa.text("SELECT trace_metrics FROM trace WHERE id = :id"), {"id": span_row_id}
        ).scalar()
        rows = admin.execute(
            sa.text(
                "SELECT is_successful FROM metric_result r JOIN trace t "
                "ON r.subject_span_id = t.span_id AND r.trace_id = t.trace_id "
                "WHERE t.id = :id AND r.level = 'metric'"
            ),
            {"id": span_row_id},
        ).scalars()
        return metrics["turn_metrics"]["metrics"][NAME], list(rows)
    finally:
        admin.close()


def _limit_after_one_turn(metric_id):
    """A judge for the first turn, then the organization's token limit."""
    judge = MagicMock()
    judge.evaluate.return_value = {
        NAME: {"is_successful": False, "score": 0.1, "metric_id": metric_id}
    }
    verdict = MagicMock(used=1, limit=1)
    return [judge, QuotaExceededError(verdict)]


def test_the_limit_partway_through_a_trace_loses_no_result(conversation):
    org_id, project_id, metric_id, trace_id, (first, later) = conversation
    for root in (first, later):
        _old_result(org_id, project_id, metric_id, root)

    with (
        patch(f"{JOBS}.rescore.build_evaluator"),
        patch(f"{JOBS}.evaluate.build_evaluator", side_effect=_limit_after_one_turn(metric_id)),
        patch(f"{JOBS}.evaluate._schedule_debounced_conversation_eval"),
    ):
        outcome, _verdicts = rescore_trace(trace_id, project_id, org_id, [metric_id])

    assert outcome is TraceOutcome.QUOTA_EXCEEDED
    # The first turn was judged again and holds the new result.
    entry, rows = _stored(first)
    assert (entry["score"], rows) == (0.1, [False])
    # The second turn was never judged again, and keeps its old result.
    entry, rows = _stored(later)
    assert (entry["score"], rows) == (0.9, [True])


def test_a_trace_judged_whole_drops_no_new_result(conversation):
    org_id, project_id, metric_id, trace_id, roots = conversation
    judge = MagicMock()
    judge.evaluate.return_value = {
        NAME: {"is_successful": False, "score": 0.2, "metric_id": metric_id}
    }

    with (
        patch(f"{JOBS}.rescore.build_evaluator"),
        patch(f"{JOBS}.evaluate.build_evaluator", return_value=judge),
    ):
        outcome, _verdicts = rescore_trace(trace_id, project_id, org_id, [metric_id])

    assert outcome is TraceOutcome.RESCORED
    for root in roots:
        entry, rows = _stored(root)
        assert (entry["score"], rows) == (0.2, [False])


PASSED = {"is_successful": True, "score": 5.0}
FAILED = {"is_successful": False, "score": 0.0}
TIMED_OUT = MetricResultBuilder.timeout(backend="rhesis", name=NAME, class_name="NumericJudge")
NOTHING_TO_JUDGE = MetricResultBuilder.success(
    score=None,
    reason="Nothing to judge.",
    is_successful=None,
    backend="rhesis",
    name=NAME,
    class_name="NumericJudge",
    extra={"not_applicable": True},
)
# What the SDK returns when the judge model's answer can't be read.
NO_VERDICT = MetricResultBuilder.success(
    score=None,
    reason="The evaluation model could not produce structured output.",
    is_successful=None,
    backend="rhesis",
    name=NAME,
    class_name="NumericJudge",
    extra={"inconclusive": True},
)


@pytest.mark.parametrize(
    "turns, counted",
    [
        pytest.param([PASSED, TIMED_OUT], "passed", id="pass-timeout"),
        pytest.param([FAILED, TIMED_OUT], "failed", id="fail-timeout"),
        pytest.param([PASSED, FAILED], "failed", id="pass-fail"),
        pytest.param([TIMED_OUT, TIMED_OUT], "error", id="every-turn-timed-out"),
        pytest.param([PASSED, NOTHING_TO_JUDGE], "passed", id="pass-not-applicable"),
        pytest.param([TIMED_OUT, NOTHING_TO_JUDGE], "error", id="timeout-not-applicable"),
        pytest.param([NOTHING_TO_JUDGE, NOTHING_TO_JUDGE], "not_applicable", id="nothing-to-judge"),
        pytest.param([NO_VERDICT, NO_VERDICT], "inconclusive", id="no-verdict"),
        pytest.param([NO_VERDICT, NOTHING_TO_JUDGE], "inconclusive", id="no-verdict-na"),
        pytest.param([NO_VERDICT, TIMED_OUT], "error", id="no-verdict-timeout"),
        pytest.param([NO_VERDICT, PASSED], "passed", id="no-verdict-pass"),
        pytest.param([NO_VERDICT, FAILED], "failed", id="no-verdict-fail"),
    ],
)
def test_the_job_counts_a_trace_once_by_what_its_turns_came_to(conversation, turns, counted):
    """The turns run together, so which one times out is not fixed; the counts don't depend
    on it."""
    org_id, project_id, metric_id, trace_id, _roots = conversation
    judges = [
        MagicMock(**{"evaluate.return_value": {NAME: {**entry, "metric_id": metric_id}}})
        for entry in turns
    ]

    with (
        patch.object(rescore_traces, "get_tenant_context", return_value=(org_id, "", project_id)),
        patch.object(rescore_traces, "set_progress"),
        patch.object(rescore_traces, "merge_job_metadata") as metadata,
        patch(f"{JOBS}.rescore.is_task_revoked", return_value=False),
        patch(f"{JOBS}.rescore.build_evaluator"),
        patch(f"{JOBS}.evaluate.build_evaluator", side_effect=judges),
    ):
        result = rescore_traces.run([trace_id], [metric_id])

    assert (result["rescored"], result["failed"]) == (1, 0)
    counts = metadata.call_args.args[0]["metric_counts"]
    above_zero = {name: {k: n for k, n in row.items() if n} for name, row in counts.items()}
    assert above_zero == {NAME: {counted: 1}}
