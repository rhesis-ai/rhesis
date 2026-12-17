"""#3014: a conversation Penelope stopped early is persisted unscored."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.engine.play import Play, run_play
from tests.backend.fixtures.engine import ran

PLAY = "rhesis.backend.jobs.execution.engine.play"
EVALUATION = "rhesis.backend.jobs.execution.evaluation"
PASSING_GOAL = {"Goal Achievement": {"is_successful": True, "score": 1.0}}


def _ctx():
    ctx = MagicMock()
    ctx.existing = set()
    ctx.test_data = {
        "test-1": {"test": MagicMock(simulate=True), "prompt_content": "", "expected_response": ""}
    }
    ctx.input_files = {}
    ctx.result_writer = None
    ctx.per_test_timeout = 30
    ctx.get_metric_configs_for_test.return_value = [{"name": "Goal Achievement"}]
    return ctx


async def _run(status):
    output = {"status": status, "conversation_summary": [{"turn": 1, "success": True}]}
    evaluator = MagicMock()
    with (
        patch(f"{PLAY}.converse", new=AsyncMock(return_value=ran(output))),
        patch(
            f"{EVALUATION}.a_evaluate_test", new=AsyncMock(return_value=PASSING_GOAL)
        ) as evaluate,
        patch("rhesis.backend.jobs.execution.engine.persist.persist_result") as persist,
    ):
        result = await run_play(_ctx(), Play("test-1"), evaluator=evaluator)
    return result, evaluate, persist.call_args.args[4]


@pytest.mark.asyncio
async def test_stopped_early_is_persisted_without_metrics():
    result, evaluate, persisted_metrics = await _run("error")

    evaluate.assert_not_called()
    assert persisted_metrics == {}
    assert result["status"] == "succeeded"


@pytest.mark.asyncio
async def test_finished_conversation_is_still_scored():
    _, evaluate, persisted_metrics = await _run("max_turns")

    evaluate.assert_called_once()
    assert persisted_metrics == PASSING_GOAL
