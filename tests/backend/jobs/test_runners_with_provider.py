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
    endpoint = SimpleNamespace(project_id=project_id, environment=None, endpoint_metadata=None)
    with (
        patch(f"{RUNNERS}._endpoint", return_value=endpoint),
        patch(f"{RUNNERS}.unreported_targets_of", return_value=None),
    ):
        yield


@contextmanager
def judging(returns=None, metrics=({"name": "m1"},)):
    """The evaluation step, with the test's metrics and the evaluator stubbed."""
    with (
        no_endpoint_lookups(),
        patch(f"{RUNNERS}.metrics_of_test", return_value=list(metrics)),
        patch(f"{RUNNERS}.MetricEvaluator"),
        patch("rhesis.backend.app.utils.user_model_utils.text_model_for"),
        patch(f"{RUNNERS}.a_evaluate_test", AsyncMock(return_value=returns or {})) as evaluate,
    ):
        yield evaluate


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

    async def test_evaluates_the_test_on_its_output(self):
        stored = provider(response={"output": "4", "context": "doc"}, source="test_result")
        judged = {"accuracy": {"score": 0.9, "is_successful": True}}
        with judging(judged) as evaluate:
            _, _, metrics = await run(one_turn_test(), stored)

        _, configs, test, output = evaluate.call_args.args
        assert configs == [{"name": "m1"}]
        assert output == {"output": "4", "context": "doc"}
        # No test run context: an in-place run's turns aren't checked for stamps.
        assert evaluate.call_args.kwargs["in_run"] is False
        assert metrics == judged

    async def test_a_runs_live_test_is_checked_for_turn_stamps(self):
        live = provider(response={"output": "4"}, source="live")
        with judging() as evaluate:
            await run(one_turn_test(), live, test_execution_context={"test_run_id": "r"})

        assert evaluate.call_args.kwargs["in_run"] is True

    async def test_a_replayed_output_is_not(self):
        # Recorded before turns may have been stamped: its turns keep their order.
        stored = provider(response={"output": "4"}, source="test_result")
        with judging() as evaluate:
            await run(one_turn_test(), stored, test_execution_context={"test_run_id": "r"})

        assert evaluate.call_args.kwargs["in_run"] is False

    async def test_no_metric_configs_is_no_metrics(self):
        stored = provider(response={"output": "4"}, source="test_result")
        with judging(metrics=()) as evaluate:
            _, _, metrics = await run(one_turn_test(), stored)

        evaluate.assert_not_called()
        assert metrics == {}


@pytest.mark.asyncio
class TestConversation:
    async def test_stored_output_is_evaluated(self):
        summary = {
            CONVERSATION_SUMMARY_KEY: [{PENELOPE_MESSAGE_KEY: "Q", TARGET_RESPONSE_KEY: "A"}]
        }
        stored = provider(response=summary, source="test_result")
        with judging({"relevance": {"score": 0.7}}) as evaluate:
            _, trace, metrics = await run(simulated_test(), stored, evaluation_model="gpt-4")

        assert evaluate.call_args.args[3] == summary
        assert trace == summary
        assert metrics == {"relevance": {"score": 0.7}}

    async def test_a_live_simulation_is_judged_by_its_metrics_alone(self):
        live = provider(response={CONVERSATION_SUMMARY_KEY: []}, execution_time=2500, source="live")
        judged = {"Goal Achievement": {"is_successful": False, "score": 0.3}}
        with judging(judged):
            _, _, metrics = await run(simulated_test(), live)

        # Penelope's own goal verdict is not merged in: the Goal Achievement metric judges.
        assert metrics == judged

    async def test_live_conversation_signals_its_trace_complete(self):
        output = {CONVERSATION_SUMMARY_KEY: [], "trace_id": "a" * 32}
        with (
            no_endpoint_lookups(project_id="proj-1"),
            patch(f"{RUNNERS}.metrics_of_test", return_value=[]),
            patch(f"{RUNNERS}._signal_conversation_complete") as signal,
        ):
            await run(simulated_test(), provider(response=output, source="live"))

        signal.assert_called_once_with(output, "proj-1", "org-1")

    async def test_stored_output_does_not_signal(self):
        with (
            no_endpoint_lookups(project_id="proj-1"),
            patch(f"{RUNNERS}.metrics_of_test", return_value=[]),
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
            source=source,
            scoreable=False,
        )
        with judging() as evaluate:
            _, _, metrics = await run(simulated_test(), output)

        assert metrics == {}
        evaluate.assert_not_called()

    async def test_scoreable_output_is_judged(self):
        output = provider(response={CONVERSATION_SUMMARY_KEY: []}, source="live")
        judged = {"Tone": {"is_successful": True, "score": 1.0}}
        with judging(judged):
            _, _, metrics = await run(simulated_test(), output)

        assert metrics == judged

    async def test_conversation_penelope_stopped_early_is_not_scored(self):
        """#3014: Penelope ended the run with status "error"; its partial transcript isn't."""
        output = provider(
            response={"status": "error", CONVERSATION_SUMMARY_KEY: [{"turn": 1}]},
            source="live",
        )
        with judging() as evaluate:
            _, _, metrics = await run(simulated_test(), output)

        assert metrics == {}
        evaluate.assert_not_called()
