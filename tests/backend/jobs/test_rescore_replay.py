"""A re-score judges a run's stored outputs again: it must not call the endpoint,
and it scores Goal Achievement on simulated tests the way a live run does.

The batch path used to receive ``reference_test_run_id`` and ignore it, so a
Parallel re-score (every re-score started from the UI) re-ran every test live.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.batch.context import ExecutionContext
from rhesis.backend.jobs.execution.batch.evaluation import evaluate_metrics
from rhesis.backend.jobs.execution.batch.invocation import run_test
from rhesis.backend.jobs.execution.constants import (
    CONVERSATION_SUMMARY_KEY,
    PENELOPE_MESSAGE_KEY,
    TARGET_RESPONSE_KEY,
)
from rhesis.sdk.spec import Expect, Simulation, TestSpec

_CONVERSATION = {
    CONVERSATION_SUMMARY_KEY: [{PENELOPE_MESSAGE_KEY: "Book a flight", TARGET_RESPONSE_KEY: "OK"}]
}


def _ctx(**overrides) -> ExecutionContext:
    defaults = dict(
        test_run=MagicMock(),
        test_set=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
    )
    defaults.update(overrides)
    return ExecutionContext(**defaults)


def _config(name: str, class_name: str) -> MagicMock:
    mc = MagicMock()
    mc.name = name
    mc.class_name = class_name
    return mc


def _simulated_test() -> SimpleNamespace:
    spec = TestSpec(
        simulation=Simulation(instructions="Be polite"), expect=Expect(goal="Book a flight")
    )
    return SimpleNamespace(id="test-1", test_metadata=None, **spec_columns(spec))


def _evaluator() -> MagicMock:
    evaluator = MagicMock()
    future = asyncio.Future()
    future.set_result({})
    evaluator.a_evaluate = MagicMock(return_value=future)
    return evaluator


class TestBatchReplay:
    @pytest.mark.asyncio
    async def test_rescore_replays_the_stored_output_without_calling_the_endpoint(self):
        ctx = _ctx(reference_test_run_id="run-0", stored_outputs={"test-1": _CONVERSATION})

        with patch(
            "rhesis.backend.jobs.execution.conversation.run_conversation",
            new=AsyncMock(side_effect=AssertionError("endpoint called")),
        ):
            result = await run_test(ctx, _simulated_test(), "test-1", {})

        assert result["output"] == _CONVERSATION
        assert result["output"] is not _CONVERSATION

    @pytest.mark.asyncio
    async def test_missing_stored_output_fails_the_test(self):
        ctx = _ctx(reference_test_run_id="run-0", stored_outputs={})

        with pytest.raises(ValueError, match="No stored output"):
            await run_test(ctx, _simulated_test(), "test-1", {})


class TestTheGoalIsAnOrdinaryMetric:
    @pytest.mark.parametrize("stored", [{"test-1": _CONVERSATION}, None], ids=["rescore", "live"])
    @pytest.mark.asyncio
    async def test_the_listed_goal_metric_runs_with_instructions(self, stored):
        goal = _config("Booking Goal", "GoalAchievementJudge")
        accuracy = _config("Accuracy", "ConversationalJudge")
        ctx = _ctx(stored_outputs=stored, per_test_metric_configs={"test-1": [goal, accuracy]})
        evaluator = _evaluator()

        await evaluate_metrics(
            ctx, evaluator, _simulated_test(), "test-1", dict(_CONVERSATION), "", "", True
        )

        metrics, _, expectations = evaluator.a_evaluate.call_args.args
        # Its own settings, not a copy of Penelope's judge or verdict.
        assert [(m.name, m.class_name) for m in metrics] == [
            ("Booking Goal", "GoalAchievementJudge"),
            ("Accuracy", "ConversationalJudge"),
        ]
        assert expectations.instructions == "Be polite"

    @pytest.mark.asyncio
    async def test_no_metrics_scores_nothing(self):
        ctx = _ctx(stored_outputs={"test-1": _CONVERSATION}, per_test_metric_configs={"x": []})
        evaluator = _evaluator()

        results = await evaluate_metrics(
            ctx, evaluator, _simulated_test(), "test-1", dict(_CONVERSATION), "", "", True
        )

        assert results == {}
        evaluator.a_evaluate.assert_not_called()

    @pytest.mark.asyncio
    async def test_unusable_contract_scores_nothing(self):
        ctx = _ctx(
            stored_outputs={"test-1": _CONVERSATION},
            per_test_metric_configs={"test-1": [_config("Accuracy", "ConversationalJudge")]},
        )
        evaluator = _evaluator()

        with patch(
            "rhesis.backend.jobs.execution.batch.evaluation.stored_contract_for_rescore",
            return_value=(False, None),
        ):
            results = await evaluate_metrics(
                ctx, evaluator, _simulated_test(), "test-1", dict(_CONVERSATION), "", "", True
            )

        assert results == {}
        evaluator.a_evaluate.assert_not_called()
