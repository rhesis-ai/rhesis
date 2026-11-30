"""A turn and a conversation evaluation of the first root, finishing together.

Each runs on its own connection with real commits, as two Celery workers would, so the
database decides who waits. Whichever commits last must set the verdict from both
stored sections.
"""

import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.outcomes import Verdict
from rhesis.backend.app.services.telemetry import evaluation_results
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

    admin = AdminSessionLocal()
    try:
        return admin.execute(
            sa.text("SELECT trace_metrics, verdict FROM trace WHERE id = :id"), {"id": first}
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


def test_both_passing_is_a_pass(conversation, slow_writes):
    _, verdict = _race(conversation, True, True)

    assert verdict == Verdict.PASS.value
