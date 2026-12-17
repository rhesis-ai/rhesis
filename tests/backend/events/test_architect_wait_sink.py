"""ArchitectWaitSink: hands a finished run or job to the waits service.

The Architect used to read Celery's task_postrun signal and work out for
itself which task completion meant a run had ended. It is a listener like any
other, so these tests pin that it only listens.
"""

from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from rhesis.backend.events.sinks.architect_wait import ArchitectWaitSink
from rhesis.backend.events.types import (
    JobCancelled,
    JobCompleted,
    JobFailed,
    JobStarted,
    TestRunFinished,
    TestRunProgressed,
)

_WAITS = "rhesis.backend.app.services.architect.waits"


def _common(**overrides):
    fields = dict(
        occurred_at=datetime.now(timezone.utc),
        organization_id=uuid4(),
        trace_id="a" * 32,
        span_id="b" * 16,
        source="test",
    )
    fields.update(overrides)
    return fields


class TestHandles:
    def test_listens_for_an_ending_only(self):
        sink = ArchitectWaitSink()
        assert sink.handles(TestRunFinished(**_common(entity_id=uuid4(), status="Completed")))
        assert sink.handles(JobCompleted(**_common(celery_task_id="t")))
        assert sink.handles(JobFailed(**_common(error_type="E", error_message="m")))
        assert sink.handles(JobCancelled(**_common()))

    def test_ignores_everything_else(self):
        sink = ArchitectWaitSink()
        assert not sink.handles(JobStarted(**_common()))
        assert not sink.handles(
            TestRunProgressed(**_common(entity_id=uuid4(), completed=1, total=2))
        )


class TestDeliver:
    def test_a_finished_run_is_handed_over_with_its_status(self):
        run_id, user_id = uuid4(), uuid4()
        event = TestRunFinished(
            **_common(entity_type="test_run", entity_id=run_id, user_id=user_id, status="Partial")
        )
        with patch(f"{_WAITS}.on_test_run_finished") as handler:
            ArchitectWaitSink().deliver(event, None)

        handler.assert_called_once_with(
            str(run_id), "Partial", str(event.organization_id), str(user_id)
        )

    def test_a_run_with_no_id_is_dropped(self):
        event = TestRunFinished(**_common(status="Completed"))
        with patch(f"{_WAITS}.on_test_run_finished") as handler:
            ArchitectWaitSink().deliver(event, None)
        handler.assert_not_called()

    def test_a_finished_job_is_handed_over_with_how_it_went(self):
        with patch(f"{_WAITS}.on_job_finished") as handler:
            ArchitectWaitSink().deliver(JobCompleted(**_common(celery_task_id="t-1")), None)
        handler.assert_called_once_with("t-1", "completed")

    def test_a_failed_job_says_so(self):
        event = JobFailed(**_common(celery_task_id="t-2", error_type="E", error_message="m"))
        with patch(f"{_WAITS}.on_job_finished") as handler:
            ArchitectWaitSink().deliver(event, None)
        handler.assert_called_once_with("t-2", "failed")

    def test_a_job_with_no_task_id_is_dropped(self):
        with patch(f"{_WAITS}.on_job_finished") as handler:
            ArchitectWaitSink().deliver(JobCompleted(**_common()), None)
        handler.assert_not_called()
