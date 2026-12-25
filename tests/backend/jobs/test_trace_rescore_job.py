"""The production re-score job: per-trace order, progress, and how it stops."""

import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from itertools import permutations
from unittest.mock import MagicMock, call, patch

import pytest
from psycopg.errors import DeadlockDetected
from sqlalchemy.exc import OperationalError

from rhesis.backend.app.constants import JobType, TraceMetricsSection
from rhesis.backend.app.crud.telemetry import NotFirstRootError
from rhesis.backend.app.schemas.rescore_metadata import RescoreVerdict, parse_rescore_metadata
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

PASSED, FAILED, ERROR = RescoreVerdict.PASSED, RescoreVerdict.FAILED, RescoreVerdict.ERROR
INCONCLUSIVE, NOT_APPLICABLE = RescoreVerdict.INCONCLUSIVE, RescoreVerdict.NOT_APPLICABLE


def _judged(outcomes):
    """Each call returns the next outcome, with no verdicts unless one is given."""
    return [o if isinstance(o, tuple) else (o, {}) for o in outcomes]


def _run_job(trace_ids, outcomes, assigned=("m1",), expired=False, revoked=None):
    progress = MagicMock()
    deadline = MagicMock()
    deadline.return_value.expired.return_value = expired
    with (
        patch.object(rescore_traces, "get_tenant_context", return_value=("org-1", "u", "p")),
        patch.object(rescore_traces, "set_progress", progress),
        patch.object(rescore_traces, "merge_job_metadata", progress.metadata),
        patch(
            f"{MODULE}._still_there",
            side_effect=lambda p, o, ids: [i for i in ids if i in assigned],
        ),
        patch(f"{MODULE}.Deadline", deadline),
        patch(f"{MODULE}.is_task_revoked", side_effect=revoked or (lambda _id: False)),
        patch(f"{MODULE}.rescore_trace", side_effect=_judged(outcomes)) as judged,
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
        progress.metadata.assert_called_with({"rescored": 2, "failed": 1, "metric_counts": {}})
        # Only the metrics that still exist are judged, and each trace is lent the
        # job's turns pool so its own turns run together.
        assert judged.call_args.args[-2] == ["m1"]
        assert isinstance(judged.call_args.args[-1], Executor)

    def test_each_metric_keeps_its_own_counts(self):
        outcomes = [
            (TraceOutcome.RESCORED, {"Tone": PASSED, "Grounded": FAILED}),
            (TraceOutcome.RESCORED, {"Tone": FAILED, "Grounded": NOT_APPLICABLE}),
            (TraceOutcome.RESCORED, {"Tone": ERROR, "Grounded": NOT_APPLICABLE}),
            (TraceOutcome.RESCORED, {"Tone": NOT_APPLICABLE}),
            (TraceOutcome.RESCORED, {"Tone": INCONCLUSIVE, "Grounded": INCONCLUSIVE}),
            (TraceOutcome.RESCORED, {"Tone": INCONCLUSIVE, "Grounded": PASSED}),
        ]

        _, progress, _ = _run_job(["a", "b", "c", "d", "e", "f"], outcomes)

        counts = progress.metadata.call_args.args[0]["metric_counts"]
        assert counts == {
            "Tone": {
                "passed": 1,
                "failed": 1,
                "error": 1,
                "not_applicable": 1,
                "inconclusive": 2,
            },
            "Grounded": {
                "passed": 1,
                "failed": 1,
                "error": 0,
                "not_applicable": 2,
                "inconclusive": 1,
            },
        }

    def test_every_finished_trace_is_in_one_of_the_metric_counts(self):
        """40 traces, 5 of them without a verdict, so none is left looking unjudged."""
        verdicts = [PASSED] * 30 + [FAILED] * 5 + [INCONCLUSIVE] * 5
        outcomes = [(TraceOutcome.RESCORED, {"Tone": verdict}) for verdict in verdicts]

        result, progress, _ = _run_job([f"t{i}" for i in range(40)], outcomes)

        tone = progress.metadata.call_args.args[0]["metric_counts"]["Tone"]
        assert (tone["passed"], tone["failed"], tone.get("inconclusive")) == (30, 5, 5)
        assert sum(tone.values()) == result["rescored"] == 40

    def test_stopping_it_ends_the_job_cancelled_and_judges_no_more(self):
        """Cancelling is cooperative. Without a check the job would keep judging, which is
        a bill the person asked us not to run up."""
        asked = []

        def revoked(_task_id):
            # Not asked at first, then asked from the second check onwards.
            asked.append(1)
            return len(asked) > 1

        # More traces than are ever in flight at once, so the ones never submitted are
        # what the check saves.
        traces = [f"t{i}" for i in range(30)]
        result, _progress, judged = _run_job(traces, [TraceOutcome.RESCORED] * 30, revoked=revoked)

        assert result["status"] == "cancelled"
        assert result["traces"] == 30
        # The traces already under way finish; the rest are never judged.
        assert judged.call_count <= rescore.RESCORE_IN_FLIGHT

    def test_the_counts_it_writes_parse_back_as_the_metadata_schema(self):
        """The drawer reads this JSONB, so one schema defines what goes in and comes out."""
        outcomes = [
            (TraceOutcome.RESCORED, {"Tone": PASSED}),
            (TraceOutcome.RESCORED, {"Tone": FAILED}),
        ]
        _, progress, _ = _run_job(["a", "b"], outcomes)

        parsed = parse_rescore_metadata(progress.metadata.call_args.args[0])

        assert parsed.rescored == 2
        assert parsed.failed == 0
        assert parsed.metric_counts["Tone"].passed == 1
        assert parsed.metric_counts["Tone"].failed == 1

    def test_counts_saved_before_errors_were_counted_still_parse(self):
        saved = {"rescored": 3, "metric_counts": {"Tone": {"passed": 1, "failed": 1}}}

        tone = parse_rescore_metadata(saved).metric_counts["Tone"]

        assert (tone.passed, tone.failed, tone.error, tone.not_applicable) == (1, 1, 0, 0)
        assert tone.inconclusive == 0

    def test_a_metric_deleted_meanwhile_stops_the_job(self):
        with pytest.raises(RescoreStopped, match="None of the chosen metrics"):
            _run_job(["a"], [], assigned=())

    def test_every_trace_failing_fails_the_job(self):
        with pytest.raises(RescoreStopped, match="failed on all 2 traces"):
            _run_job(["a", "b"], [TraceOutcome.FAILED, TraceOutcome.FAILED])

    def test_the_token_limit_stops_the_job_and_says_so(self):
        # Traces land as they finish, so which one hits the limit first is not fixed.
        outcomes = [TraceOutcome.RESCORED, TraceOutcome.QUOTA_EXCEEDED]

        with pytest.raises(RescoreStopped, match="of 2 traces.*token limit"):
            _run_job(["a", "b"], outcomes)

    def test_the_rest_never_start_once_the_limit_is_reached(self):
        """Only what was already in flight can run after the limit, not the whole list."""
        traces = [f"t{i}" for i in range(rescore.RESCORE_IN_FLIGHT * 5)]
        judged = MagicMock(return_value=(TraceOutcome.QUOTA_EXCEEDED, {}))

        with (
            patch.object(rescore_traces, "get_tenant_context", return_value=("o", "u", "p")),
            patch.object(rescore_traces, "set_progress"),
            patch.object(rescore_traces, "merge_job_metadata"),
            patch(f"{MODULE}._still_there", return_value=["m1"]),
            patch(f"{MODULE}.rescore_trace", judged),
            pytest.raises(RescoreStopped),
        ):
            rescore_traces.run(traces, ["m1"])

        assert judged.call_count <= rescore.RESCORE_IN_FLIGHT
        assert judged.call_count < len(traces)

    def test_a_slow_trace_doesnt_hold_back_the_ones_behind_it(self):
        """Progress follows what has landed, not the order the traces were submitted.

        The slow trace is submitted first and only finishes once two later traces have
        been counted. Reading the futures in submission order would never reach that
        count, so the slow one would wait out its timeout instead.
        """
        started, release = threading.Event(), threading.Event()
        events = []

        def judge(trace_id, *_a):
            if trace_id == "slow":
                started.set()
                if not release.wait(timeout=5):
                    events.append("waited in vain")
                events.append("slow done")
            else:
                started.wait(timeout=5)
            return TraceOutcome.RESCORED, {}

        def moved(current, _total):
            if current == 2:
                events.append("two counted")
                release.set()

        with (
            patch.object(rescore_traces, "get_tenant_context", return_value=("o", "u", "p")),
            patch.object(rescore_traces, "set_progress", MagicMock(side_effect=moved)),
            patch.object(rescore_traces, "merge_job_metadata"),
            patch(f"{MODULE}._still_there", return_value=["m1"]),
            patch(f"{MODULE}.rescore_trace", side_effect=judge),
        ):
            result = rescore_traces.run(["slow", "a", "b"], ["m1"])

        assert result["rescored"] == 3
        assert events == ["two counted", "slow done"]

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
        outcome, _verdicts = rescore_trace("trace-1", *ARGS)
        return outcome, turn


def _verdicts_of(patches):
    with patches[0], patches[1], patches[2], patches[3], patches[4]:
        return rescore_trace("trace-1", *ARGS)[1]


TURN, CONVERSATION = TraceMetricsSection.TURN, TraceMetricsSection.CONVERSATION


@pytest.mark.unit
class TestTurnsTogether:
    """A long conversation judges its turns at once rather than one after another."""

    def _trace(self, turn, roots=4):
        order, patches = _phases([(f"r{i}", False) for i in range(roots)], turn=turn)
        with (
            patches[0],
            patches[1],
            patches[2],
            patches[3],
            patches[4],
            ThreadPoolExecutor(max_workers=rescore.RESCORE_TURN_CONCURRENCY) as turns,
        ):
            return rescore_trace("trace-1", *ARGS, turns=turns)

    def test_every_turn_is_under_way_before_any_of_them_finishes(self):
        started = threading.Barrier(4, timeout=5)

        def turn(*_a, **k):
            # Each turn waits for the other three; one at a time would time out here.
            started.wait()
            return {"status": "success", "span_id": f"span-{k['root_span_id']}"}

        outcome, _verdicts = self._trace(turn)

        assert outcome is TraceOutcome.RESCORED

    def test_a_turn_at_the_token_limit_still_stops_the_trace(self):
        def turn(*_a, **k):
            if k["root_span_id"] == "r2":
                return {"status": "quota_exceeded"}
            return {"status": "success", "span_id": f"span-{k['root_span_id']}"}

        outcome, _verdicts = self._trace(turn)

        assert outcome is TraceOutcome.QUOTA_EXCEEDED

    def test_a_failed_turn_drops_the_turns_that_have_not_started(self):
        """The trace has failed either way, so the turns still queued should cost nothing."""
        release = threading.Event()
        seen = []

        def turn(*_a, **k):
            seen.append(k["root_span_id"])
            if k["root_span_id"] == "r0":
                raise RuntimeError("the judge failed")
            # Holds the one worker, so the turns behind it stay queued and cancellable.
            release.wait(timeout=5)
            return {"status": "success", "span_id": f"span-{k['root_span_id']}"}

        _order, patches = _phases([(f"r{i}", False) for i in range(4)], turn=turn)
        try:
            with (
                patches[0],
                patches[1],
                patches[2],
                patches[3],
                patches[4],
                ThreadPoolExecutor(max_workers=1) as turns,
            ):
                with pytest.raises(RuntimeError):
                    rescore_trace("trace-1", *ARGS, turns=turns)
                release.set()
        finally:
            release.set()

        assert "r3" not in seen

    def test_without_a_pool_the_turns_run_in_order(self):
        seen = []

        def turn(*_a, **k):
            seen.append(k["root_span_id"])
            return {"status": "success", "span_id": f"span-{k['root_span_id']}"}

        _order, patches = _phases([(f"r{i}", False) for i in range(3)], turn=turn)
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            rescore_trace("trace-1", *ARGS)

        assert seen == ["r0", "r1", "r2"]


@pytest.mark.unit
class TestOneTrace:
    @pytest.mark.parametrize(
        "units, verdict",
        [
            ((PASSED, ERROR, NOT_APPLICABLE), PASSED),
            ((FAILED, ERROR, PASSED), FAILED),
            ((ERROR, NOT_APPLICABLE, INCONCLUSIVE), ERROR),
            ((INCONCLUSIVE, NOT_APPLICABLE, NOT_APPLICABLE), INCONCLUSIVE),
            ((NOT_APPLICABLE, NOT_APPLICABLE, NOT_APPLICABLE), NOT_APPLICABLE),
        ],
    )
    def test_a_metric_has_one_verdict_whatever_order_its_units_come_in(self, units, verdict):
        """Two turns and the conversation. A unit it judged decides, then one it errored on."""
        for order in permutations(units):
            phases = [
                {"status": "success", "span_id": f"span-{i}", "verdicts": {"Tone": unit}}
                for i, unit in enumerate(order)
            ]
            _, patches = _phases([("r1", True), ("r2", True)], phases[:2], phases[2:])

            assert _verdicts_of(patches) == {"Tone": verdict}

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
