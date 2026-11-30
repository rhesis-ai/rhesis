"""The production re-score job: per-trace order, progress, and stopping at the token limit."""

from unittest.mock import MagicMock, call, patch

import pytest

from rhesis.backend.app.constants import JobType
from rhesis.backend.app.crud.telemetry import NotFirstRootError
from rhesis.backend.app.services.job_deadlines import job_time_limits
from rhesis.backend.celery.queues import TASK_ROUTES
from rhesis.backend.jobs.telemetry import rescore
from rhesis.backend.jobs.telemetry.rescore import (
    RescoreStopped,
    TraceOutcome,
    rescore_trace,
    rescore_traces,
)
from rhesis.backend.jobs.tracking import job_type_for

ARGS = ("project-1", "org-1", ["m1"], ["Relevance"])
MODULE = "rhesis.backend.jobs.telemetry.rescore"


def _run_job(trace_ids, outcomes):
    progress = MagicMock()
    with (
        patch.object(rescore_traces, "get_tenant_context", return_value=("org-1", "u", "p")),
        patch.object(rescore_traces, "set_progress", progress),
        patch(f"{MODULE}.rescore_trace", side_effect=outcomes),
    ):
        return rescore_traces.run(trace_ids, ["m1"], ["Relevance"]), progress


@pytest.mark.unit
class TestTheJob:
    def test_its_type_and_queue(self):
        assert job_type_for(rescore_traces.name) == JobType.TRACE_RESCORE.value
        assert TASK_ROUTES[rescore_traces.name]["queue"] == "long-jobs"
        assert JobType.TRACE_RESCORE.value in job_time_limits()

    def test_progress_goes_up_one_per_finished_trace(self):
        outcomes = [TraceOutcome.RESCORED, TraceOutcome.FAILED, TraceOutcome.RESCORED]

        result, progress = _run_job(["a", "b", "c"], outcomes)

        assert result == {"status": "success", "traces": 3, "rescored": 2, "failed": 1}
        assert progress.call_args_list == [call(0, 3), call(1, 3), call(2, 3), call(3, 3)]

    def test_the_token_limit_stops_the_job_and_says_so(self):
        outcomes = [TraceOutcome.RESCORED, TraceOutcome.QUOTA_EXCEEDED]

        with pytest.raises(RescoreStopped, match="after 1 of 2 traces.*token limit"):
            _run_job(["a", "b"], outcomes)

    def test_batches_after_the_limit_never_start(self):
        traces = [f"t{i}" for i in range(rescore.RESCORE_BATCH_SIZE + 5)]
        outcomes = [TraceOutcome.QUOTA_EXCEEDED] * rescore.RESCORE_BATCH_SIZE

        with (
            patch.object(rescore_traces, "get_tenant_context", return_value=("o", "u", "p")),
            patch.object(rescore_traces, "set_progress"),
            patch(f"{MODULE}.rescore_trace", side_effect=outcomes) as judged,
            pytest.raises(RescoreStopped),
        ):
            rescore_traces.run(traces, ["m1"], ["Relevance"])

        assert judged.call_count == rescore.RESCORE_BATCH_SIZE


def _phases(roots, turn=None, conversation=None, quota=True):
    order = []
    turn = turn or (lambda *a, **k: order.append(("turn", k["root_span_id"])) or {})
    conversation = conversation or (lambda *a, **k: order.append(("conversation",)) or {})
    patches = (
        patch(f"{MODULE}._quota_left", return_value=quota),
        patch(f"{MODULE}._clear", side_effect=lambda *a: order.append(("clear",)) or roots),
        patch.object(rescore.evaluate_turn_trace_metrics, "run", side_effect=turn),
        patch.object(rescore.evaluate_conversation_trace_metrics, "run", side_effect=conversation),
    )
    return order, patches


def _rescore(patches):
    with patches[0], patches[1], patches[2] as turn, patches[3] as conversation:
        return rescore_trace("trace-1", *ARGS), turn, conversation


@pytest.mark.unit
class TestOneTrace:
    def test_results_go_first_then_each_turn_then_the_conversation(self):
        order, patches = _phases([("r1", True), ("r2", True)])

        outcome, turn, _ = _rescore(patches)

        assert outcome is TraceOutcome.RESCORED
        assert order == [("clear",), ("turn", "r1"), ("turn", "r2"), ("conversation",)]
        assert turn.call_args.kwargs == {
            "root_span_id": "r2",
            "force": True,
            "metric_ids": ["m1"],
        }

    def test_a_trace_without_a_conversation_has_no_conversation_phase(self):
        order, patches = _phases([("r1", False)])

        _rescore(patches)

        assert order == [("clear",), ("turn", "r1")]

    def test_nothing_is_removed_at_the_token_limit(self):
        order, patches = _phases([("r1", False)], quota=False)

        outcome, _, _ = _rescore(patches)

        assert outcome is TraceOutcome.QUOTA_EXCEEDED
        assert order == []

    def test_a_phase_at_the_token_limit_stops(self):
        order, patches = _phases([("r1", False)], turn=lambda *a, **k: {"status": "quota_exceeded"})

        outcome, _, _ = _rescore(patches)

        assert outcome is TraceOutcome.QUOTA_EXCEEDED

    def test_a_first_root_that_changed_is_read_again_once(self):
        attempts = []

        def conversation(*a, **k):
            attempts.append(1)
            if len(attempts) == 1:
                raise NotFirstRootError("moved")
            return {"status": "success"}

        _, patches = _phases([("r1", True)], conversation=conversation)

        outcome, _, _ = _rescore(patches)

        assert outcome is TraceOutcome.RESCORED
        assert len(attempts) == 2
