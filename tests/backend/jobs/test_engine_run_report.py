"""The engine's run report counts each play once, by how it ended."""

import logging

from rhesis.backend.jobs.execution.engine.profiling import ResourceSnapshot, log_run_report


def test_cancelled_plays_are_not_counted_as_ok(caplog):
    snapshot = ResourceSnapshot.take()
    with caplog.at_level(logging.INFO):
        log_run_report(
            before=snapshot,
            after=snapshot,
            wall_time_ms=1000,
            total_plays=6,
            counts={"succeeded": 2, "failed": 1, "cancelled": 3},
            concurrency=1,
        )
    assert "(ok=2 fail=1 skip=0 rejected=0 cancelled=3)" in caplog.text
