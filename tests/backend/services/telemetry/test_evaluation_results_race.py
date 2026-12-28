"""Writers of the first root's results, finishing together.

A turn and a conversation evaluation, and a reviewer's annotation, each run on their own
connection with real commits, as two Celery workers and a request would, so the database
decides who waits. Whichever commits last must see what the others stored.
"""

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import AISpanAttributes
from rhesis.backend.app.crud.telemetry import move_spans_to_trace
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.outcomes import Verdict
from rhesis.backend.app.services.annotation import create_annotation
from rhesis.backend.app.services.telemetry import evaluation_results
from rhesis.backend.app.utils.crud_utils import get_or_create_status
from tests.backend.fixtures.database import AdminSessionLocal

pytestmark = pytest.mark.integration

# Held between locking the span and writing its section: long enough that an unlocked
# pair of evaluations would both read the span before either wrote.
HOLD_SECONDS = 0.3


def _insert_span(admin, org_id, project_id, trace_id, offset):
    start = datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(seconds=offset)
    return admin.execute(
        sa.text(
            """
            INSERT INTO trace (
                trace_id, span_id, parent_span_id, project_id, organization_id, environment,
                span_name, span_kind, start_time, end_time, duration_ms, status_code,
                attributes, events, links, resource
            )
            VALUES (
                :trace_id, :span_id, NULL, CAST(:project AS uuid), CAST(:org AS uuid),
                'production', 'function.chat', 'INTERNAL', :start, :end, 1.0, 'OK',
                '{}', '[]', '[]', '{}'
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
        },
    ).scalar()


@pytest.fixture
def conversation(real_commit_test_db):
    """A committed org, project and two-turn trace; returns (org, project, first root id)."""
    admin = AdminSessionLocal()
    try:
        org = models.Organization(name=f"first-root-race-{uuid.uuid4().hex[:8]}")
        admin.add(org)
        admin.flush()
        project = models.Project(name="race", organization_id=org.id)
        admin.add(project)
        admin.flush()
        org_id, project_id = str(org.id), str(project.id)
        trace_id = uuid.uuid4().hex
        first = _insert_span(admin, org_id, project_id, trace_id, 0)
        _insert_span(admin, org_id, project_id, trace_id, 10)
        admin.commit()
    finally:
        admin.close()
    real_commit_test_db.info["_owned_org_ids"].append(org_id)
    return org_id, project_id, first


def _metrics(name, passed):
    return {"execution_time": 1.0, "metrics": {name: {"is_successful": passed}}}


def _evaluate(org_id, project_id, span_row_id, record, results):
    db = SessionLocal()
    try:
        bind_scope_to_session(db, org_id, "", project_id)
        span = db.get(models.Trace, span_row_id)
        db.commit()
        record(db, span, results, [])
        return span.trace_id
    finally:
        db.close()


def _race(conversation, turn_passed, conversation_passed):
    org_id, project_id, first = conversation
    jobs = [
        (evaluation_results.record_turn_results, _metrics("Fast", turn_passed)),
        (evaluation_results.record_conversation_results, _metrics("Goal", conversation_passed)),
    ]
    barrier = threading.Barrier(len(jobs))
    errors = []

    def run(record, results):
        barrier.wait()
        try:
            _evaluate(org_id, project_id, first, record, results)
        except Exception as exc:  # surfaced in the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=run, args=job) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not any(thread.is_alive() for thread in threads), "an evaluation never finished"
    assert not errors, errors

    return _stored(first)


def _stored(span_row_id):
    admin = AdminSessionLocal()
    try:
        return admin.execute(
            sa.text("SELECT trace_metrics, verdict FROM trace WHERE id = :id"),
            {"id": span_row_id},
        ).one()
    finally:
        admin.close()


@pytest.fixture
def slow_writes(monkeypatch):
    """Hold each evaluation between taking the span and writing its section."""
    store = evaluation_results.store_trace_rows

    def held(*args, **kwargs):
        time.sleep(HOLD_SECONDS)
        return store(*args, **kwargs)

    monkeypatch.setattr(evaluation_results, "store_trace_rows", held)


@pytest.mark.parametrize(
    "turn_passed,conversation_passed",
    [(True, False), (False, True)],
    ids=["conversation-fails", "turn-fails"],
)
def test_the_verdict_counts_both_evaluations(
    conversation, slow_writes, turn_passed, conversation_passed
):
    trace_metrics, verdict = _race(conversation, turn_passed, conversation_passed)

    assert set(trace_metrics) == {"turn_metrics", "conversation_metrics"}
    assert verdict == Verdict.FAIL.value


@pytest.mark.parametrize("move_first", [False, True], ids=["evaluation-first", "move-first"])
def test_results_end_on_the_trace_their_turn_moves_to(conversation, slow_writes, move_first):
    org_id, project_id, first = conversation
    source = uuid.uuid4().hex
    trace_of = sa.text("SELECT trace_id FROM trace WHERE id = :id")
    with AdminSessionLocal() as admin:
        target = admin.execute(trace_of, {"id": first}).scalar()
        turn = _insert_span(admin, org_id, project_id, source, 20)
        admin.commit()

    def evaluate():
        record = evaluation_results.record_turn_results
        return _evaluate(org_id, project_id, turn, record, _metrics("Fast", True))

    def move():
        with SessionLocal() as db:
            bind_scope_to_session(db, org_id, "", project_id)
            move_spans_to_trace(db, source, target, None, AISpanAttributes.SOURCE_TRACE_ID)
            time.sleep(HOLD_SECONDS)
            db.commit()

    with ThreadPoolExecutor() as pool:
        running = {}
        for job in (move, evaluate) if move_first else (evaluate, move):
            running[job] = pool.submit(job)
            time.sleep(HOLD_SECONDS / 3)
        running[move].result(timeout=30)
        seen = running[evaluate].result(timeout=30)

    # The evaluation goes on with the trace it found the turn in.
    assert seen == (target if move_first else source)
    results_of = sa.text("SELECT trace_id FROM metric_result WHERE span_row_id = :id")
    with AdminSessionLocal() as admin:
        assert admin.execute(results_of, {"id": turn}).scalars().all() == [target]


def test_both_passing_is_a_pass(conversation, slow_writes):
    _, verdict = _race(conversation, True, True)

    assert verdict == Verdict.PASS.value


@pytest.fixture
def reviewer(conversation):
    """A user of the org and its Fail status; returns (user id, Fail status id)."""
    org_id, project_id, _ = conversation
    admin = AdminSessionLocal()
    try:
        user = models.User(email=f"race-{uuid.uuid4().hex[:8]}@example.com", organization_id=org_id)
        admin.add(user)
        admin.commit()
        user_id = str(user.id)
    finally:
        admin.close()
    db = SessionLocal()
    try:
        bind_scope_to_session(db, org_id, user_id, "")
        fail = get_or_create_status(db, "Fail", "TestResult", organization_id=org_id)
        db.commit()
        return user_id, str(fail.id)
    finally:
        db.close()


def _annotate_goal(conversation, reviewer):
    """A reviewer fails the Goal metric through the annotation service."""
    org_id, project_id, first = conversation
    user_id, fail_id = reviewer
    db = SessionLocal()
    try:
        bind_scope_to_session(db, org_id, user_id, project_id)
        data = schemas.AnnotationCreate(
            entity_type="Trace",
            entity_id=first,
            status_id=fail_id,
            target={"type": "metric", "reference": "Goal"},
        )
        create_annotation(db, data, db.get(models.User, user_id))
    finally:
        db.close()


def test_a_reviewers_override_survives_the_race(conversation, reviewer, slow_writes):
    """Overrides are put back in Python under the lock; both evaluations keep them."""
    org_id, project_id, first = conversation
    record = evaluation_results.record_conversation_results
    _evaluate(org_id, project_id, first, record, _metrics("Goal", True))
    _annotate_goal(conversation, reviewer)

    trace_metrics, verdict = _race(conversation, True, True)

    goal = trace_metrics["conversation_metrics"]["metrics"]["Goal"]
    assert set(trace_metrics) == {"turn_metrics", "conversation_metrics"}
    assert (goal["is_successful"], goal["override"]["original_value"]) == (False, True)
    assert verdict == Verdict.FAIL.value


def test_an_annotation_waits_for_an_evaluation(conversation, reviewer, slow_writes):
    """An annotation rewrites the span's results in Python. Taken while an evaluation holds
    the span, it must wait and rewrite what the evaluation stored, not what it read."""
    org_id, project_id, first = conversation
    record = evaluation_results.record_conversation_results
    _evaluate(org_id, project_id, first, record, _metrics("Goal", True))
    errors = []

    def evaluate_turn():
        try:
            turn = _metrics("Fast", True)
            _evaluate(org_id, project_id, first, evaluation_results.record_turn_results, turn)
        except Exception as exc:  # surfaced in the assertion below
            errors.append(exc)

    evaluation = threading.Thread(target=evaluate_turn)
    evaluation.start()
    time.sleep(HOLD_SECONDS / 3)  # the evaluation holds the span by now
    _annotate_goal(conversation, reviewer)
    evaluation.join(timeout=30)
    assert not evaluation.is_alive() and not errors, errors

    trace_metrics, verdict = _stored(first)
    assert set(trace_metrics) == {"turn_metrics", "conversation_metrics"}
    assert trace_metrics["conversation_metrics"]["metrics"]["Goal"]["is_successful"] is False
    assert verdict == Verdict.FAIL.value
