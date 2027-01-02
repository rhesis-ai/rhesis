"""#3014: a conversation Penelope stopped early is saved unscored."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.services.test_interpretation import ContractResolution
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.batch.runner import _execute_single_test, _Limits

BATCH = "rhesis.backend.jobs.execution.batch"
PASSING_GOAL = {"Goal Achievement": {"is_successful": True, "score": 1.0}}


async def _run(status):
    """One conversation that ends with *status*, its goal judged as passed by Penelope."""
    test = MagicMock(test_configuration={"goal": "Book a flight"}, test_metadata={})
    ctx = ExecutionContext(
        test_config=MagicMock(),
        test_run=MagicMock(attributes={}),
        test_set=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
        metric_configs=[MagicMock(class_name="Judge")],
        test_data={"t1": {"test": test, "prompt_content": "", "expected_response": ""}},
        contracts={"t1": ContractResolution({}, True)},
        tests_with_files=set(),
    )
    conversation = {
        "status": status,
        "conversation_summary": [{"turn": 1, "success": True}],
        "metrics": PASSING_GOAL,
    }
    penelope = MagicMock()
    penelope.a_execute_test = AsyncMock(
        return_value=MagicMock(model_dump=MagicMock(return_value=conversation))
    )
    evaluator = MagicMock(a_evaluate=AsyncMock(return_value={"Tone": {"score": 1.0}}))
    target = MagicMock(reported_version_info=None, conversation_trace_id=None, _deferred_traces=[])
    with (
        patch(f"{BATCH}.runner.is_multi_turn_test", return_value=True),
        patch(f"{BATCH}.invocation.is_multi_turn_test", return_value=True),
        patch(f"{BATCH}.evaluation.is_multi_turn_test", return_value=True),
        patch(f"{BATCH}.evaluation.conversation_trace", return_value=MagicMock()),
        patch(
            "rhesis.backend.jobs.execution.penelope_target.BackendEndpointTarget",
            return_value=target,
        ),
        patch(f"{BATCH}.persist.persist_result") as persist,
    ):
        result = await _execute_single_test(ctx, "t1", _Limits.of(ctx), penelope, evaluator)
    return result, evaluator.a_evaluate, persist.call_args.args[4]


@pytest.mark.asyncio
async def test_stopped_early_is_saved_without_metrics():
    """Not even the goal: a verdict would be about a conversation that never finished."""
    result, evaluate, saved_metrics = await _run("error")

    evaluate.assert_not_called()
    assert saved_metrics == {}
    assert result["status"] == "succeeded"


@pytest.mark.asyncio
async def test_finished_conversation_is_still_scored():
    _, evaluate, saved_metrics = await _run("max_turns")

    evaluate.assert_called_once()
    assert saved_metrics == {**PASSING_GOAL, "Tone": {"score": 1.0}}
