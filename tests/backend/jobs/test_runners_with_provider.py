"""TestRunner with an injected OutputProvider, for one-response tests and conversations."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.constants import (
    CONVERSATION_SUMMARY_KEY,
    PENELOPE_MESSAGE_KEY,
    TARGET_RESPONSE_KEY,
)
from rhesis.backend.jobs.execution.executors.output_providers import TestOutput
from rhesis.backend.jobs.execution.executors.runners import TestRunner
from rhesis.sdk.spec import Expect, Simulation, TestSpec, Turn

RUNNERS = "rhesis.backend.jobs.execution.executors.runners"


def one_turn_test() -> SimpleNamespace:
    spec = TestSpec(turns=[Turn(input="What is 2+2?", expect=Expect(response="4"))])
    return SimpleNamespace(
        id="test-1", test_metadata=None, test_configuration=None, **spec_columns(spec)
    )


def simulated_test(goal: str = "Greet") -> SimpleNamespace:
    spec = TestSpec(simulation=Simulation(), expect=Expect(goal=goal))
    return SimpleNamespace(id="test-1", test_metadata=None, **spec_columns(spec))


def scripted_conversation_test() -> SimpleNamespace:
    spec = TestSpec(turns=[Turn(input="Q"), Turn(input="And then?")])
    return SimpleNamespace(id="test-1", test_metadata=None, **spec_columns(spec))


def provider(**output) -> MagicMock:
    mock = MagicMock()
    mock.get_output = AsyncMock(return_value=TestOutput(**output))
    return mock


@contextmanager
def no_endpoint_lookups(project_id=None):
    with (
        patch(f"{RUNNERS}._get_endpoint_routing", return_value=(project_id, None)),
        patch(f"{RUNNERS}.unreported_targets_of", return_value=None),
    ):
        yield


async def run(test, output_provider, **kwargs):
    return await TestRunner().run(
        db=MagicMock(),
        test=test,
        endpoint_id="ep-1",
        organization_id="org-1",
        user_id="user-1",
        output_provider=output_provider,
        **kwargs,
    )


@pytest.mark.asyncio
class TestOneResponse:
    async def test_uses_injected_provider(self):
        stored = provider(response={"output": "stored response"}, source="test_result")

        exec_time, result, metrics = await run(one_turn_test(), stored, evaluate_metrics=False)

        stored.get_output.assert_awaited_once()
        assert stored.get_output.await_args.kwargs["test_id"] == "test-1"
        assert result == {"output": "stored response"}
        assert exec_time == 0
        assert metrics == {}

    async def test_defaults_to_live_output(self):
        with patch(f"{RUNNERS}.LiveOutput") as live_class:
            live_class.return_value = provider(
                response={"output": "live response"}, execution_time=150.0
            )
            exec_time, result, _ = await TestRunner().run(
                db=MagicMock(),
                test=one_turn_test(),
                endpoint_id="ep-1",
                organization_id="org-1",
                execution_model="gpt-4",
                evaluation_model="judge",
                evaluate_metrics=False,
            )

        live_class.assert_called_once_with(model="gpt-4", evaluation_model="judge")
        assert result == {"output": "live response"}
        assert exec_time == 150.0

    async def test_evaluates_the_first_turn(self):
        stored = provider(response={"output": "4", "context": "doc"}, source="test_result")
        with (
            no_endpoint_lookups(),
            patch(f"{RUNNERS}.get_test_metrics", return_value=[{"name": "accuracy"}]),
            patch(f"{RUNNERS}.prepare_metric_configs", return_value=[{"name": "accuracy"}]),
            patch(f"{RUNNERS}.MetricEvaluator"),
            patch("rhesis.backend.app.utils.user_model_utils.text_model_for"),
            patch(
                f"{RUNNERS}.evaluate_single_turn_metrics",
                return_value={"accuracy": {"score": 0.9, "is_successful": True}},
            ) as evaluate,
            patch(f"{RUNNERS}.evaluate_multi_turn_metrics") as conversation_eval,
        ):
            _, _, metrics = await run(one_turn_test(), stored)

        kwargs = evaluate.call_args.kwargs
        assert kwargs["prompt_content"] == "What is 2+2?"
        assert kwargs["expected_response"] == "4"
        assert kwargs["context"] == ["doc"]
        conversation_eval.assert_not_called()
        assert metrics == {"accuracy": {"score": 0.9, "is_successful": True}}

    async def test_no_metric_configs_is_no_metrics(self):
        stored = provider(response={"output": "4"}, source="test_result")
        with (
            no_endpoint_lookups(),
            patch(f"{RUNNERS}.get_test_metrics", return_value=[]),
            patch(f"{RUNNERS}.prepare_metric_configs", return_value=[]),
            patch(f"{RUNNERS}.evaluate_single_turn_metrics") as evaluate,
        ):
            _, _, metrics = await run(one_turn_test(), stored)

        evaluate.assert_not_called()
        assert metrics == {}


@pytest.mark.asyncio
class TestConversation:
    async def test_stored_output_is_evaluated_with_the_goal(self):
        summary = {
            CONVERSATION_SUMMARY_KEY: [{PENELOPE_MESSAGE_KEY: "Q", TARGET_RESPONSE_KEY: "A"}]
        }
        stored = provider(response=summary, source="test_result")
        with (
            no_endpoint_lookups(),
            patch(
                f"{RUNNERS}.evaluate_multi_turn_metrics",
                return_value={"relevance": {"score": 0.7}},
            ) as evaluate,
        ):
            _, trace, metrics = await run(simulated_test(), stored, evaluation_model="gpt-4")

        kwargs = evaluate.call_args.kwargs
        assert kwargs["stored_output"] == summary
        assert kwargs["model"] == "gpt-4"
        # Penelope isn't running, so the re-score scores the goal itself.
        assert kwargs["score_goal"] is True
        assert kwargs["exclude_class_names"] is None
        assert trace == summary
        assert metrics == {"relevance": {"score": 0.7}}

    async def test_live_simulation_keeps_penelope_metrics_and_merges_more(self):
        live = provider(
            response={CONVERSATION_SUMMARY_KEY: []},
            execution_time=2500,
            metrics={"Goal Achievement": {"is_successful": True, "score": 0.95}},
            source="live",
        )
        with (
            no_endpoint_lookups(),
            patch(
                f"{RUNNERS}.evaluate_multi_turn_metrics",
                return_value={"Tone Judge": {"is_successful": False, "score": 0.3}},
            ) as evaluate,
        ):
            _, _, metrics = await run(simulated_test(), live)

        kwargs = evaluate.call_args.kwargs
        assert kwargs["exclude_class_names"] == {"GoalAchievementJudge"}
        assert kwargs["score_goal"] is False
        assert metrics == {
            "Goal Achievement": {"is_successful": True, "score": 0.95},
            "Tone Judge": {"is_successful": False, "score": 0.3},
        }

    async def test_live_script_has_no_goal_to_score(self):
        live = provider(response={CONVERSATION_SUMMARY_KEY: [], "status": "script_ended"})
        with (
            no_endpoint_lookups(),
            patch(f"{RUNNERS}.evaluate_multi_turn_metrics", return_value={}) as evaluate,
        ):
            await run(scripted_conversation_test(), live)

        kwargs = evaluate.call_args.kwargs
        assert kwargs["exclude_class_names"] is None
        assert kwargs["score_goal"] is False

    async def test_live_conversation_signals_its_trace_complete(self):
        output = {CONVERSATION_SUMMARY_KEY: [], "trace_id": "a" * 32}
        with (
            no_endpoint_lookups(project_id="proj-1"),
            patch(f"{RUNNERS}.evaluate_multi_turn_metrics", return_value={}),
            patch(f"{RUNNERS}._signal_conversation_complete") as signal,
        ):
            await run(simulated_test(), provider(response=output, source="live"))

        signal.assert_called_once_with(output, "proj-1", "org-1")

    async def test_stored_output_does_not_signal(self):
        with (
            no_endpoint_lookups(project_id="proj-1"),
            patch(f"{RUNNERS}.evaluate_multi_turn_metrics", return_value={}),
            patch(f"{RUNNERS}._signal_conversation_complete") as signal,
        ):
            await run(
                simulated_test(),
                provider(response={CONVERSATION_SUMMARY_KEY: []}, source="test_result"),
            )

        signal.assert_not_called()


@pytest.mark.asyncio
class TestUnscoreable:
    """A run with nothing to judge reports Error: no metric runs, so none is paid for."""

    @pytest.mark.parametrize("source", ["live", "test_result"])
    async def test_unscoreable_output_skips_every_metric(self, source):
        output = provider(
            response={"status": "error", "error": "could not be scored"},
            metrics={"goal_achievement": {"is_successful": True, "score": 1.0}},
            source=source,
            scoreable=False,
        )
        with patch(f"{RUNNERS}.evaluate_multi_turn_metrics") as evaluate:
            _, _, metrics = await run(simulated_test(), output)

        assert metrics == {}
        evaluate.assert_not_called()

    async def test_scoreable_output_keeps_metrics(self):
        output = provider(
            response={CONVERSATION_SUMMARY_KEY: []},
            metrics={"goal_achievement": {"is_successful": True, "score": 1.0}},
            source="live",
        )
        with (
            no_endpoint_lookups(),
            patch(f"{RUNNERS}.evaluate_multi_turn_metrics", return_value={}),
        ):
            _, _, metrics = await run(simulated_test(), output)

        assert metrics == {"goal_achievement": {"is_successful": True, "score": 1.0}}

    async def test_conversation_penelope_stopped_early_is_not_scored(self):
        """#3014: Penelope ended the run with status "error"; its partial transcript isn't."""
        output = provider(
            response={"status": "error", CONVERSATION_SUMMARY_KEY: [{"turn": 1}]},
            metrics={"goal_achievement": {"is_successful": True, "score": 1.0}},
            source="live",
        )
        with patch(f"{RUNNERS}.evaluate_multi_turn_metrics") as evaluate:
            _, _, metrics = await run(simulated_test(), output)

        assert metrics == {}
        evaluate.assert_not_called()
