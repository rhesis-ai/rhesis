"""The on_test_phase callback chain that drives the verdict grid's live columns.

Every test that enters the batch must eventually report "done", or the
grid's completed count never reaches total and the progress readout stalls
short of 100% forever.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.batch.invocation import TestOutput
from rhesis.backend.jobs.execution.batch.runner import _execute_single_test, _Limits, run_batch


def _ctx(test_ids, **values):
    return ExecutionContext(
        test_config=MagicMock(),
        test_run=MagicMock(attributes={}),
        test_set=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
        test_data={
            tid: {
                "test": MagicMock(category=None),
                "prompt_content": "prompt",
                "expected_response": "",
            }
            for tid in test_ids
        },
        tests_with_files=set(),
        **{"recovery_rounds": 0, **values},
    )


RUNNER = "rhesis.backend.jobs.execution.batch.runner"


@pytest.mark.unit
class TestPhaseReporting:
    def test_skipped_test_still_reports_done(self):
        """An idempotency skip returns before any phase fires, so without an
        explicit report the test would sit in-flight forever.
        """
        ctx = _ctx(["t1"])
        ctx.existing_result_ids = {"t1"}
        phases = []

        asyncio.run(run_batch(ctx, ["t1"], on_test_phase=lambda tid, p: phases.append((tid, p))))

        assert phases == [("t1", "done")]

    def test_missing_prefetch_data_still_reports_done(self):
        ctx = _ctx([])
        phases = []

        async def _run():
            return await _execute_single_test(
                ctx, "t1", _Limits.of(ctx), on_test_phase=lambda tid, p: phases.append((tid, p))
            )

        assert asyncio.run(_run())["error"] == "Test data not pre-fetched"

        assert phases == [("t1", "done")]

    def test_recovery_pass_keeps_reporting_phases(self):
        """Without on_test_phase threaded into the recovery round the live
        grid freezes on the main pass's last state for the whole retry.
        """
        ctx = _ctx(["t1"], recovery_rounds=1)
        phases = []
        # The first attempt fails, so a recovery round runs.
        attempts = [RuntimeError("boom"), TestOutput(response={"output": "fine"})]

        with (
            patch(f"{RUNNER}.get_output", side_effect=attempts),
            patch(f"{RUNNER}._save_result"),
        ):
            (result,) = asyncio.run(
                run_batch(ctx, ["t1"], on_test_phase=lambda tid, p: phases.append(p))
            )

        assert result["status"] == "succeeded"
        assert phases == ["generating", "done", "generating", "evaluating", "done"]


@pytest.mark.unit
class TestFailureNarrationIsNotThrottled:
    def test_every_failure_emits_its_error(self):
        """The throttle keeps activity-log volume down, but a failure line
        carries the error text -- the reason to read the log at all.

        One endpoint slot, so completion order is submission order and ``current`` is the
        test's index: the failures below sit at odd positions, which the throttle
        (every 2nd test) would skip.
        """
        test_ids = [f"t{i}" for i in range(40)]
        ctx = _ctx(test_ids, batch_concurrency=1)
        emits = []

        # 0-indexed t2/t4/t6 complete as current=3/5/7 -- all odd.
        failing = {"t2", "t4", "t6"}

        async def _fake_single(ctx, test_id, limits, *args, **kwargs):
            async with limits.endpoint:
                if test_id in failing:
                    return {"test_id": test_id, "status": "failed", "error": f"boom-{test_id}"}
                return {"test_id": test_id, "status": "succeeded"}

        with patch(f"{RUNNER}._execute_single_test", side_effect=_fake_single):
            asyncio.run(run_batch(ctx, test_ids, on_emit=emits.append))

        failure_lines = [m for m in emits if "failed" in m]
        assert len(failure_lines) == 3
        for tid in failing:
            assert any(f"boom-{tid}" in m for m in failure_lines)

        # The successes are still throttled -- 40 tests must not produce 40 lines.
        assert len(emits) < 40
