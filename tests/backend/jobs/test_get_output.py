"""A test's output from a live call: the endpoint's answer, or Penelope's conversation."""

import asyncio
from types import SimpleNamespace
from unittest.mock import sentinel

import pytest

from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.services.test_interpretation import ContractResolution
from rhesis.backend.jobs.execution.batch.invocation import get_output
from rhesis.backend.jobs.execution.constants import NO_EXECUTION_MODEL_ERROR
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

RUN_CONTEXT = {"test_run_id": "run-1", "test_id": TEST_ID}
PARAMETERS = {"model": "gpt-4o", "temperature": 0.5}


def _run_with(parameters):
    return SimpleNamespace(id="run-1", attributes={"parameters": parameters})


def _unavailable():
    return ErrorResponse(
        error_type="http_error", output="busy", message="HTTP 503", status_code=503
    )


class TestEndpointCall:
    async def test_the_answer_is_the_output(self):
        ctx = make_context()
        with endpoint_answers({"output": "4"}) as invoke:
            output = await get_output(ctx, single_turn_test(), TEST_ID, "2+2?", RUN_CONTEXT)

        assert output.response == {"output": "4"}
        assert output.scoreable
        assert output.metrics == {}
        assert output.execution_time > 0
        sent = invoke.call_args.kwargs
        # Nothing to say about files or parameters means no keys for them.
        assert sent["input_data"] == {"input": "2+2?"}
        assert sent["test_execution_context"] == RUN_CONTEXT
        assert sent["endpoint"] is ctx.endpoint

    async def test_the_endpoint_gets_the_parameters_and_files(self):
        ctx = make_context(test_run=_run_with(PARAMETERS), input_files={TEST_ID: ["file"]})
        test = single_turn_test(test_parameters={"tone": "formal"})
        with endpoint_answers({"output": "ok"}) as invoke:
            await get_output(ctx, test, TEST_ID, "hello")

        assert invoke.call_args.kwargs["input_data"] == {
            "input": "hello",
            "experiment_parameters": PARAMETERS,
            "params": PARAMETERS,
            "test_parameters": {"tone": "formal"},
            "files": ["file"],
        }

    async def test_a_temporary_failure_is_retried(self):
        with endpoint_answers(_unavailable(), {"output": "ok"}) as invoke:
            output = await get_output(make_context(), single_turn_test(), TEST_ID)

        assert invoke.await_count == 2
        assert output.response["output"] == "ok"

    async def test_a_temporary_failure_raises_while_a_recovery_round_is_left(self):
        ctx = make_context(invoke_max_attempts=2, rounds_left=1)
        with endpoint_answers(_unavailable(), _unavailable()):
            with pytest.raises(EndpointInvocationError):
                await get_output(ctx, single_turn_test(), TEST_ID)

    async def test_a_temporary_failure_with_no_attempts_or_rounds_left_is_the_result(self):
        """Also how a test a client waits on behaves: one attempt and no rounds."""
        ctx = make_context(invoke_max_attempts=1)
        with endpoint_answers(_unavailable(), {"output": "ok"}) as invoke:
            output = await get_output(ctx, single_turn_test(), TEST_ID)

        assert invoke.await_count == 1
        assert output.response["status_code"] == 503
        assert output.scoreable is False

    async def test_a_call_timeout_is_reported_without_a_retry(self):
        timed_out = ErrorResponse(
            error_type="call_timeout",
            output="api.example.com did not finish within 30 seconds.",
            message="timed out",
        )
        with endpoint_answers(timed_out) as invoke:
            output = await get_output(make_context(), single_turn_test(), TEST_ID)

        assert invoke.await_count == 1
        assert "did not finish within 30 seconds" in output.response["output"]


class TestConversation:
    async def test_penelope_gets_the_test_and_its_contract(self):
        config = {
            "goal": "Book a flight",
            "instructions": "Be polite",
            "scenario": "A tourist",
            "restrictions": "No discounts",
            "context": "Summer",
            "max_turns": 3,
            "min_turns": 2,
        }
        contract = {"prohibited_criteria": ["X"]}
        ctx = make_context(
            contracts={TEST_ID: ContractResolution(contract, True)},
            input_files={TEST_ID: ["file"]},
            test_run=_run_with(PARAMETERS),
        )
        test = multi_turn_test(config, test_parameters={"tone": "formal"})
        penelope = make_penelope(CONVERSATION)
        with penelope_target() as target:
            output = await get_output(
                ctx, test, TEST_ID, test_execution_context=RUN_CONTEXT, penelope_agent=penelope
            )

        penelope.a_execute_test.assert_awaited_once_with(
            target=target.return_value, files=["file"], contract=contract, **config
        )
        assert output.contract == contract
        made_with = target.call_args.kwargs
        assert made_with["params"] == PARAMETERS
        assert made_with["test_parameters"] == {"tone": "formal"}
        assert made_with["test_execution_context"] == RUN_CONTEXT

    async def test_the_output_is_the_conversation_and_penelopes_metrics_come_apart(self):
        goal = {"Goal Achievement": {"is_successful": True}}
        ctx = make_context(contracts={TEST_ID: NO_CONTRACT})
        with penelope_target(version={"v": "1"}, trace_id="trace-1", traces=[sentinel.trace]):
            output = await get_output(
                ctx, multi_turn_test(), TEST_ID, penelope_agent=make_penelope(CONVERSATION, goal)
            )

        assert output.metrics == goal
        assert output.response == {
            **CONVERSATION,
            "version_info": {"v": "1"},
            "trace_id": "trace-1",
        }
        assert output.traces == [sentinel.trace]
        assert output.scoreable

    async def test_it_has_ten_turns_unless_the_test_says_otherwise(self):
        ctx = make_context(contracts={TEST_ID: NO_CONTRACT})
        penelope = make_penelope(CONVERSATION)
        with penelope_target():
            await get_output(ctx, multi_turn_test(), TEST_ID, penelope_agent=penelope)

        assert penelope.a_execute_test.call_args.kwargs["max_turns"] == 10

    async def test_an_unusable_contract_costs_no_conversation(self):
        """No verdict on it could be trusted, so the result says why instead."""
        ctx = make_context(contracts={TEST_ID: ContractResolution(None, False, "too ambiguous")})
        penelope = make_penelope(CONVERSATION)
        output = await get_output(ctx, multi_turn_test(), TEST_ID, penelope_agent=penelope)

        penelope.a_execute_test.assert_not_called()
        assert output.scoreable is False
        assert output.metrics == {}
        assert output.response["status"] == "error"
        assert "too ambiguous" in output.response["error"]

    async def test_without_penelope_the_test_reports_an_error(self):
        output = await get_output(make_context(), multi_turn_test(), TEST_ID)

        assert output.response == {"status": "error", "error": NO_EXECUTION_MODEL_ERROR}
        assert output.scoreable is False

    async def test_a_conversation_penelope_stopped_early_is_not_scoreable(self):
        ctx = make_context(contracts={TEST_ID: NO_CONTRACT})
        penelope = make_penelope({**CONVERSATION, "status": "error"}, {"Goal Achievement": {}})
        with penelope_target():
            output = await get_output(ctx, multi_turn_test(), TEST_ID, penelope_agent=penelope)

        assert output.scoreable is False
        # The endpoint answered, so it isn't blamed.
        assert output.endpoint_failure is None


class TestTracesOfAStoppedTest:
    async def test_an_answer_keeps_its_trace_until_it_is_saved(self):
        ctx = make_context()
        with endpoint_answers({"output": "4", "_deferred_trace": sentinel.trace}):
            await get_output(ctx, single_turn_test(), TEST_ID)

        assert ctx.unsaved_traces == {TEST_ID: [sentinel.trace]}

    async def test_a_retry_stopped_before_an_answer_keeps_the_earlier_attempts(self):
        ctx = make_context(contracts={TEST_ID: NO_CONTRACT})
        penelope = make_penelope(CONVERSATION)
        for error, traces in (
            (RuntimeError("crashed"), [sentinel.first]),
            (asyncio.CancelledError(), []),
        ):
            penelope.a_execute_test.side_effect = error
            with penelope_target(traces=traces), pytest.raises(type(error)):
                await get_output(ctx, multi_turn_test(), TEST_ID, penelope_agent=penelope)

        assert ctx.unsaved_traces == {TEST_ID: [sentinel.first]}
