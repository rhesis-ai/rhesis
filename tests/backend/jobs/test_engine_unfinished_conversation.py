"""#3014: a conversation Penelope stopped early is persisted unscored."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.engine.play import Play, run_play
from tests.backend.fixtures.engine import SavedPlays, ran

PLAY = "rhesis.backend.jobs.execution.engine.play"
EVALUATION = "rhesis.backend.jobs.execution.evaluation"
PASSING_GOAL = {"Goal Achievement": {"is_successful": True, "score": 1.0}}


def _ctx():
    ctx = MagicMock()
    ctx.existing = set()
    ctx.test_data = {"test-1": MagicMock(simulate=True)}
    ctx.input_files = {}
    ctx.result_writer = SavedPlays()
    ctx.per_test_timeout = 30
    ctx.per_test_metric_configs = {"test-1": [{"name": "Goal Achievement"}]}
    ctx.evaluator = MagicMock()
    return ctx


async def _run(status):
    output = {"status": status, "conversation_summary": [{"turn": 1, "success": True}]}
    ctx = _ctx()
    with (
        patch(f"{PLAY}.converse", new=AsyncMock(return_value=ran(output))),
        patch(
            f"{EVALUATION}.a_evaluate_test", new=AsyncMock(return_value=PASSING_GOAL)
        ) as evaluate,
    ):
        result = await run_play(ctx, Play("test-1"))
    (saved,) = ctx.result_writer.saved
    return result, evaluate, saved[3]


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
