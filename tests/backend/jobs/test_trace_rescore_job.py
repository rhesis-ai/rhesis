"""The production re-score job: per-trace order, progress, and how it stops."""

from unittest.mock import MagicMock, call, patch

import pytest
from psycopg.errors import DeadlockDetected
from sqlalchemy.exc import OperationalError

from rhesis.backend.app.constants import JobType, TraceMetricsSection
from rhesis.backend.app.crud.telemetry import NotFirstRootError
from rhesis.backend.app.services.job_deadlines import job_time_limits
from rhesis.backend.app.utils.deadline import JobTimeLimitExceeded
from rhesis.backend.celery.queues import TASK_ROUTES
from rhesis.backend.jobs.telemetry import rescore
from rhesis.backend.jobs.telemetry.rescore import (
    RescoreStopped,
    TraceOutcome,
    rescore_trace,
    rescore_traces,
)
from rhesis.backend.jobs.tracking import job_type_for

ARGS = ("project-1", "org-1", ["m1"])
MODULE = "rhesis.backend.jobs.telemetry.rescore"


def _run_job(trace_ids, outcomes, assigned=("m1",), expired=False):
    progress = MagicMock()
    deadline = MagicMock()
    deadline.return_value.expired.return_value = expired
    with (
        patch.object(rescore_traces, "get_tenant_context", return_value=("org-1", "u", "p")),
        patch.object(rescore_traces, "set_progress", progress),
        patch.object(rescore_traces, "merge_job_metadata", progress.metadata),
        patch(
            f"{MODULE}._still_assigned",
            side_effect=lambda p, o, ids: [i for i in ids if i in assigned],
        ),
        patch(f"{MODULE}.Deadline", deadline),
        patch(f"{MODULE}.rescore_trace", side_effect=outcomes) as judged,
    ):
        return rescore_traces.run(trace_ids, ["m1", "m2"]), progress, judged


@pytest.mark.unit
class TestTheJob:
    def test_its_type_and_queue(self):
        assert job_type_for(rescore_traces.name) == JobType.TRACE_RESCORE.value
        assert TASK_ROUTES[rescore_traces.name]["queue"] == "long-jobs"
        assert JobType.TRACE_RESCORE.value in job_time_limits()

    def test_progress_goes_up_one_per_finished_trace(self):
        outcomes = [TraceOutcome.RESCORED, TraceOutcome.FAILED, TraceOutcome.RESCORED]

        result, progress, judged = _run_job(["a", "b", "c"], outcomes)

        assert result == {
            "status": "success",
            "traces": 3,
            "rescored": 2,
            "failed": 1,
            "dropped_metrics": ["m2"],
        }
        assert progress.call_args_list == [call(0, 3), call(1, 3), call(2, 3), call(3, 3)]
        # Re-scored and failed traces are counted apart for the dialog.
        progress.metadata.assert_called_with({"rescored": 2, "failed": 1})
        # Only the metrics still assigned to the project are judged.
        assert judged.call_args.args[-1] == ["m1"]

    def test_no_metric_still_assigned_stops_before_any_trace(self):
        with pytest.raises(RescoreStopped, match="None of the chosen metrics"):
            _run_job(["a"], [], assigned=())

    def test_every_trace_failing_fails_the_job(self):
        with pytest.raises(RescoreStopped, match="failed on all 2 traces"):
            _run_job(["a", "b"], [TraceOutcome.FAILED, TraceOutcome.FAILED])

    def test_the_token_limit_stops_the_job_and_says_so(self):
        outcomes = [TraceOutcome.RESCORED, TraceOutcome.QUOTA_EXCEEDED]

        with pytest.raises(RescoreStopped, match="after 1 of 2 traces.*token limit"):
            _run_job(["a", "b"], outcomes)

    def test_batches_after_the_limit_never_start(self):
        traces = [f"t{i}" for i in range(rescore.RESCORE_BATCH_SIZE + 5)]
        outcomes = [TraceOutcome.QUOTA_EXCEEDED] * rescore.RESCORE_BATCH_SIZE
        judged = MagicMock(side_effect=outcomes)

        with (
            patch.object(rescore_traces, "get_tenant_context", return_value=("o", "u", "p")),
            patch.object(rescore_traces, "set_progress"),
            patch.object(rescore_traces, "merge_job_metadata"),
            patch(f"{MODULE}._still_assigned", return_value=["m1"]),
            patch(f"{MODULE}.rescore_trace", judged),
            pytest.raises(RescoreStopped),
        ):
            rescore_traces.run(traces, ["m1"])

        assert judged.call_count == rescore.RESCORE_BATCH_SIZE

    def test_no_trace_starts_past_the_time_limit(self):
        with pytest.raises(JobTimeLimitExceeded, match="after 0 of 2 traces.*time limit"):
            _run_job(["a", "b"], [], expired=True)


def _phases(roots, turn=None, conversation=None, quota=True, stale=None):
    order = []

    def turned(*a, **k):
        order.append(("turn", k["root_span_id"]))
        return {"status": "success", "span_id": f"span-{k['root_span_id']}"}

    def conversed(*a, **k):
        order.append(("conversation",))
        return {"status": "success", "span_id": "span-r1"}

    def removed(*a):
        order.append(("remove_stale", tuple(a[-1])))

    patches = (
        patch(f"{MODULE}._quota_left", return_value=quota),
        patch(f"{MODULE}._roots", return_value=roots),
        patch.object(rescore.evaluate_turn_trace_metrics, "run", side_effect=turn or turned),
        patch.object(
            rescore.evaluate_conversation_trace_metrics,
            "run",
            side_effect=conversation or conversed,
        ),
        patch(f"{MODULE}._remove_stale", side_effect=stale or removed),
    )
    return order, patches


def _rescore(patches):
    with patches[0], patches[1], patches[2] as turn, patches[3], patches[4]:
        return rescore_trace("trace-1", *ARGS), turn


TURN, CONVERSATION = TraceMetricsSection.TURN, TraceMetricsSection.CONVERSATION


@pytest.mark.unit
class TestOneTrace:
    def test_each_turn_then_the_conversation_then_stale_results_go(self):
        order, patches = _phases([("r1", True), ("r2", True)])

        outcome, turn = _rescore(patches)

        assert outcome is TraceOutcome.RESCORED
        written = ((TURN, "span-r1"), (TURN, "span-r2"), (CONVERSATION, "span-r1"))
        assert order == [
            ("turn", "r1"),
            ("turn", "r2"),
            ("conversation",),
            ("remove_stale", written),
        ]
        assert turn.call_args.kwargs == {"root_span_id": "r2", "force": True, "metric_ids": ["m1"]}

    def test_a_phase_with_nothing_to_judge_isnt_kept(self):
        order, patches = _phases([("r1", False)], turn=lambda *a, **k: {"status": "no_metrics"})

        _rescore(patches)

        assert order == [("remove_stale", ())]

    def test_nothing_is_removed_at_the_token_limit(self):
        order, patches = _phases([("r1", False)], quota=False)

        outcome, _ = _rescore(patches)

        assert outcome is TraceOutcome.QUOTA_EXCEEDED
        assert order == []

    def test_a_phase_at_the_token_limit_stops_before_removing_anything(self):
        order, patches = _phases(
            [("r1", True)], conversation=lambda *a, **k: {"status": "quota_exceeded"}
        )

        outcome, _ = _rescore(patches)

        assert outcome is TraceOutcome.QUOTA_EXCEEDED
        assert order == [("turn", "r1")]

    def test_a_first_root_that_changed_is_read_again_once(self):
        attempts = []

        def conversation(*a, **k):
            attempts.append(1)
            if len(attempts) == 1:
                raise NotFirstRootError("moved")
            return {"status": "success", "span_id": "span-r1"}

        _, patches = _phases([("r1", True)], conversation=conversation)

        outcome, _ = _rescore(patches)

        assert outcome is TraceOutcome.RESCORED
        assert len(attempts) == 2

    def test_removing_stale_results_retries_a_deadlock_once(self):
        attempts = []

        def stale(*a):
            attempts.append(1)
            if len(attempts) == 1:
                raise OperationalError("UPDATE", {}, DeadlockDetected())

        _, patches = _phases([("r1", False)], stale=stale)

        outcome, _ = _rescore(patches)

        assert outcome is TraceOutcome.RESCORED
        assert len(attempts) == 2
