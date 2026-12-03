"""The on_test_phase EVALUATING callback in TestRunner.

This gives the sequential execution path a real generating -> evaluating boundary for the
Summary grid's animation: it fires between the output provider call and metric evaluation.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.constants import CONVERSATION_SUMMARY_KEY
from rhesis.backend.jobs.execution.executors.output_providers import TestOutput
from rhesis.backend.jobs.execution.executors.runners import TestRunner
from rhesis.sdk.spec import Expect, Simulation, TestSpec, Turn

ONE_TURN = TestSpec(turns=[Turn(input="What is 2+2?", expect=Expect(response="4"))])
SIMULATED = TestSpec(simulation=Simulation(), expect=Expect(goal="Greet"))


async def _run(on_test_phase, spec=ONE_TURN, response=None):
    mock_provider = MagicMock()
    mock_provider.get_output = AsyncMock(
        return_value=TestOutput(
            response=response if response is not None else {"output": "ok"},
            source="test_result",
        )
    )
    test = SimpleNamespace(id="test-1", test_metadata=None, **spec_columns(spec))
    return await TestRunner().run(
        db=MagicMock(),
        test=test,
        endpoint_id="ep-1",
        organization_id="org-1",
        user_id="user-1",
        evaluate_metrics=False,
        output_provider=mock_provider,
        on_test_phase=on_test_phase,
    )


@pytest.mark.asyncio
class TestOnTestPhase:
    async def test_fires_evaluating_once_output_is_obtained(self):
        calls = []
        await _run(lambda test_id, phase: calls.append((test_id, phase)))
        assert calls == [("test-1", TestPhase.EVALUATING)]

    async def test_fires_for_a_conversation(self):
        calls = []
        await _run(
            lambda test_id, phase: calls.append((test_id, phase)),
            spec=SIMULATED,
            response={CONVERSATION_SUMMARY_KEY: [{"turn": 1}]},
        )
        assert calls == [("test-1", TestPhase.EVALUATING)]

    async def test_fires_even_on_an_http_error_response(self):
        # Generation still finished; the test just has no metrics to evaluate.
        calls = []
        await _run(
            lambda test_id, phase: calls.append((test_id, phase)),
            response={"error": True, "error_type": "http_error", "status_code": 500},
        )
        assert calls == [("test-1", TestPhase.EVALUATING)]

    async def test_is_optional(self):
        # The in-place/playground service never passes it.
        _, result, _ = await _run(None)
        assert result == {"output": "ok"}

    async def test_a_raising_callback_does_not_break_execution(self):
        def boom(test_id, phase):
            raise RuntimeError("boom")

        _, result, _ = await _run(boom)
        assert result == {"output": "ok"}
