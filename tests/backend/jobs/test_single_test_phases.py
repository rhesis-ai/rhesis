"""The phases one test reports to the live grid: generating, evaluating, done."""

from unittest.mock import patch

import pytest

from rhesis.backend.app.services.test_run_timing import TestPhase
from rhesis.backend.jobs.execution.batch import runner
from tests.backend.jobs.execution_doubles import (
    CONVERSATION,
    NO_CONTRACT,
    TEST_ID,
    endpoint_answers,
    make_context,
    make_penelope,
    multi_turn_test,
    penelope_target,
    single_turn_test,
)

pytestmark = pytest.mark.unit

ALL_PHASES = [TestPhase.GENERATING, TestPhase.EVALUATING, TestPhase.DONE]
REJECTED = {"error": True, "error_type": "http_error", "status_code": 400, "output": "No"}


async def _execute(test, answer=None, on_test_phase=None, penelope=None):
    ctx = make_context(
        contracts={TEST_ID: NO_CONTRACT},
        test_data={TEST_ID: {"test": test, "prompt_content": "hi", "expected_response": ""}},
    )
    save = "rhesis.backend.jobs.execution.batch.persist.persist_result"
    with endpoint_answers(answer), penelope_target(), patch(save):
        return await runner._execute_single_test(
            ctx, TEST_ID, runner._Limits.of(ctx), penelope, on_test_phase=on_test_phase
        )


async def _phases(test, answer=None, penelope=None):
    seen = []
    await _execute(test, answer, lambda *call: seen.append(call), penelope)
    assert {test_id for test_id, _ in seen} == {TEST_ID}
    return [phase for _, phase in seen]


@pytest.mark.parametrize("answer", [{"output": "ok"}, REJECTED], ids=["answer", "rejection"])
async def test_evaluating_starts_once_the_endpoint_answered(answer):
    """Even with no metrics to run: generating is over."""
    assert await _phases(single_turn_test(), answer) == ALL_PHASES


async def test_a_conversation_reports_the_same_phases():
    assert await _phases(multi_turn_test(), penelope=make_penelope(CONVERSATION)) == ALL_PHASES


async def test_a_test_with_no_output_is_never_evaluating():
    phases = await _phases(single_turn_test(), RuntimeError("no answer"))
    assert phases == [TestPhase.GENERATING, TestPhase.DONE]


async def test_the_callback_is_optional():
    result = await _execute(single_turn_test(), {"output": "ok"})
    assert result["status"] == "succeeded"


async def test_a_broken_callback_does_not_break_the_test():
    def broken(test_id, phase):
        raise RuntimeError("boom")

    result = await _execute(single_turn_test(), {"output": "ok"}, broken)
    assert result["status"] == "succeeded"
