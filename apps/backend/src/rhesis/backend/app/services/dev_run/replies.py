"""The agent's replies in a run, for reading what the checks passed or failed."""

from __future__ import annotations

from typing import Any, Dict, List

from sqlalchemy import select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.services.dev_run.failures import clip, prune, reply_of, test_labels
from rhesis.backend.app.services.dev_run.holdout import held_out_tests

PAGE_SIZE = 20
REPLY_CHARS = 600


def run_replies(
    db: Session, test_run: Any, skip: int = 0, limit: int = PAGE_SIZE
) -> List[Dict[str, Any]]:
    """A page of the run's replies with their verdicts, a test's repeats together, without
    those of held-out tests."""
    result, trace = models.TestResult, models.Trace
    query = select(
        result.id, result.test_id, result.repeat_index, result.verdict, result.test_output
    ).where(result.test_run_id == test_run.id, result.deleted_at.is_(None))
    if held_out := held_out_tests(db, [test_run]):
        query = query.where(result.test_id.notin_(held_out))
    rows = db.execute(
        query.order_by(result.test_id, result.repeat_index, result.id).offset(skip).limit(limit)
    ).all()
    traces = dict(
        db.execute(
            select(trace.test_result_id, trace.trace_id)
            .where(trace.test_result_id.in_([row.id for row in rows]))
            .order_by(trace.test_result_id, trace.start_time)
            .distinct(trace.test_result_id)
        ).all()
    )
    labels = test_labels(db, (str(row.test_id) for row in rows))
    return [
        prune(
            {
                "test": labels.get(str(row.test_id), str(row.test_id)),
                "repeat": row.repeat_index,
                "verdict": row.verdict,
                "reply": clip(reply_of(row.test_output), REPLY_CHARS),
                "trace_id": traces.get(row.id),
            }
        )
        for row in rows
    ]
