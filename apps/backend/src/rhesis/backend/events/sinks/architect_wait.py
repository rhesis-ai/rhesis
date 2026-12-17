"""Ends an Architect turn's wait when the work it waited for is over.

The Architect used to learn this from Celery's ``task_postrun`` signal and
work out for itself which task completion meant a run had ended. It is a
listener like any other, so it listens like one: the events already say when
a run or a job finished, and this sink hands them to the service that knows
who was waiting.

Opens no database session and does one Redis read for an event nobody is
waiting on, which is almost all of them. Non-critical: failing to wake a
session must never fail the work that was being watched.
"""

import logging
from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.events.types import (
    JobCancelled,
    JobCompleted,
    JobFailed,
    PlatformEvent,
    TestRunFinished,
)

logger = logging.getLogger(__name__)

_HANDLED = (TestRunFinished, JobCompleted, JobFailed, JobCancelled)

_OUTCOME = {
    JobCompleted: "completed",
    JobFailed: "failed",
    JobCancelled: "was cancelled",
}


class ArchitectWaitSink:
    name = "architect_wait"
    critical = False

    def handles(self, event: PlatformEvent) -> bool:
        return isinstance(event, _HANDLED)

    def deliver(self, event: PlatformEvent, db: Optional[Session]) -> None:
        # Imported here, not at module scope: registering this sink happens
        # at ``events`` import time, and the service reaches Celery to start
        # the next turn.
        from rhesis.backend.app.services.architect import waits

        if isinstance(event, TestRunFinished):
            if not event.entity_id:
                return
            waits.on_test_run_finished(
                str(event.entity_id),
                event.status,
                str(event.organization_id),
                str(event.user_id) if event.user_id else "",
            )
            return

        if not event.celery_task_id:
            return
        waits.on_job_finished(event.celery_task_id, _OUTCOME[type(event)])
