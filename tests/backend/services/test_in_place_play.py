"""`POST /tests/execute`: one play run in place, with the engine's conversation and judge steps."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services import test_execution
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.constants import NO_EXECUTION_MODEL_ERROR
from rhesis.backend.jobs.execution.conversation import (
    ContractResolution,
    Conversation,
    signal_conversation_done,
)
from rhesis.sdk.spec import ErrorKind, ReplyExpect, RunError, Simulation, StopReason, TestSpec
from tests.backend.fixtures.outputs import conversation, failed, reply

_INTERPRETATION_SERVICE = "rhesis.backend.app.services.test_interpretation"
# The real one would resolve a default model and make a live LLM call.
_RESOLVE_CONTRACT = "rhesis.backend.app.services.test_execution.resolve_contract"
_SIGNAL = "rhesis.backend.app.services.telemetry.trace_metrics_cache.signal_conversation_complete"
_JUDGES = "rhesis.backend.app.services.telemetry.evaluation_context.judges_conversations"


def _test(spec: TestSpec, test_parameters=None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(), test_metadata=None, test_parameters=test_parameters, **spec_columns(spec)
    )


def _one_message(text: str = "What is 2+2?") -> SimpleNamespace:
    return _test(
        TestSpec(
            messages=[{"role": "user", "content": text}],
            expect={"replies": [ReplyExpect(response="4")]},
        )
    )


def _simulated(goal: str = "Greet the user") -> SimpleNamespace:
    return _test(TestSpec(simulation=Simulation(goal=goal, max_messages=3)))


def _endpoint(project_id=None) -> Endpoint:
    return Endpoint(
        id=uuid4(),
        name="ep",
        url="https://ep.example.com",
        connection_type="REST",
        project_id=project_id,
        organization_id=uuid4(),
    )


@contextmanager
def _endpoint_answers(*responses):
    """The endpoint service, files and span writes stubbed; yields the service."""
    service = MagicMock()
    service.invoke_endpoint = AsyncMock(side_effect=list(responses) or [{"output": "ok"}])
    with (
        patch.object(test_execution, "load_test_files", return_value=[]),
        patch("rhesis.backend.app.services.invokers.tracing.persist_deferred_traces") as persist,
        patch(
            "rhesis.backend.jobs.execution.penelope_target.get_endpoint_service",
            return_value=service,
        ),
    ):
        service.persist = persist
        yield service


async def _converse(test, model=None, evaluation_model=None) -> Conversation:
    return await test_execution._converse(
        MagicMock(), test, _endpoint(), "org-1", "user-1", model, evaluation_model
    )


def _penelope(status="success"):
    result = SimpleNamespace(status=status, findings=[], conversation_summary=[], model_info=None)
    agent = MagicMock()
    agent.a_execute_test = AsyncMock(return_value=result)
    return MagicMock(return_value=agent), agent


@pytest.mark.asyncio
class TestConverse:
    async def test_one_message_keeps_the_endpoints_own_response(self):
        with _endpoint_answers({"output": "hello world"}) as service:
            conversation = await _converse(_one_message())

        assert len(conversation.output.user_messages) == 1
        assert conversation.output.last_reply == "hello world"
        assert conversation.output.scoreable is True
        assert service.invoke_endpoint.await_args.kwargs["input_data"]["input"] == "What is 2+2?"

    async def test_the_tests_parameters_are_sent(self):
        test = _test(
            TestSpec(messages=[{"role": "user", "content": "hi"}]),
            test_parameters={"tone": "formal"},
        )
        with _endpoint_answers() as service:
            await _converse(test)

        sent = service.invoke_endpoint.await_args.kwargs["input_data"]
        assert sent["test_parameters"] == {"tone": "formal"}

    async def test_deferred_traces_are_written(self):
        deferred = MagicMock(trace_id="a" * 32)
        with _endpoint_answers({"output": "ok", "_deferred_trace": deferred}) as service:
            await _converse(_one_message())

        assert service.persist.call_args.args[1] == [deferred]

    async def test_one_attempt_because_a_client_is_waiting(self):
        """Retry waits would outlast the HTTP request."""
        unavailable = ErrorResponse(
            error_type="http_error", output="busy", message="HTTP 503", status_code=503
        )
        with _endpoint_answers(unavailable, {"output": "ok"}) as service:
            conversation = await _converse(_one_message("hi"))

        assert service.invoke_endpoint.await_count == 1
        # A transient failure comes back as the result: there are no recovery rounds here.
        assert conversation.output.endpoint_failure().status_code == 503
        assert conversation.output.scoreable is False

    async def test_runs_penelope_and_records_why_she_stopped(self):
        agent_class, agent = _penelope("success")
        with (
            _endpoint_answers(),
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution(None, True)),
            patch("rhesis.penelope.PenelopeAgent", agent_class),
        ):
            conversation = await _converse(_simulated(), model=MagicMock())

        assert conversation.output.scoreable is True
        assert conversation.output.stop_reason == StopReason.GOAL_ACHIEVED
        kwargs = agent.a_execute_test.await_args.kwargs
        assert (kwargs["goal"], kwargs["max_turns"], kwargs["history"]) == ("Greet the user", 3, [])

    async def test_no_execution_model_does_not_start_penelope(self):
        """Penelope would build its own default: not the run's model, and unstamped."""
        with (
            _endpoint_answers() as service,
            patch(_RESOLVE_CONTRACT) as resolve,
            patch("rhesis.penelope.PenelopeAgent") as agent_class,
        ):
            conversation = await _converse(_simulated(), model=None)

        agent_class.assert_not_called()
        resolve.assert_not_called()
        service.invoke_endpoint.assert_not_awaited()
        assert conversation.output.error.message == NO_EXECUTION_MODEL_ERROR
        assert conversation.output.scoreable is False

    async def test_a_test_that_does_not_simulate_builds_no_penelope(self):
        with _endpoint_answers(), patch("rhesis.penelope.PenelopeAgent") as agent_class:
            await _converse(_one_message(), model=MagicMock())

        agent_class.assert_not_called()

    async def test_unusable_contract_does_not_run_the_conversation(self):
        """Every verdict would be discarded, so running it would only bill the org."""
        agent_class, agent = _penelope()
        evaluation_model = MagicMock()
        with (
            _endpoint_answers() as service,
            patch(
                _RESOLVE_CONTRACT, return_value=ContractResolution(None, False, "too ambiguous")
            ) as resolve,
            patch("rhesis.penelope.PenelopeAgent", agent_class),
        ):
            conversation = await _converse(_simulated(), MagicMock(), evaluation_model)

        agent.a_execute_test.assert_not_awaited()
        service.invoke_endpoint.assert_not_awaited()
        assert conversation.output.scoreable is False
        # The run's own evaluation model interprets, and the result says why it couldn't.
        assert resolve.call_args.args[3] is evaluation_model
        assert "too ambiguous" in conversation.output.error.message

    async def test_string_model_is_stamped_before_penelope_receives_it(self):
        """Penelope's own string branch would build a model with no usage provenance."""
        agent_class, _ = _penelope()
        stamped_model = MagicMock()
        with (
            _endpoint_answers(),
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution(None, True)),
            patch(
                "rhesis.backend.app.utils.user_model_utils.ensure_language_model",
                return_value=stamped_model,
            ) as mock_ensure,
            patch("rhesis.penelope.PenelopeAgent", agent_class),
        ):
            await _converse(_simulated(), model="vertex_ai/gemini-2.5-flash")

        mock_ensure.assert_called_once_with("vertex_ai/gemini-2.5-flash")
        agent_class.assert_called_once_with(model=stamped_model)


@contextmanager
def _judging(returns=None, metrics=({"name": "m1"},)):
    """The judge step, with the test's metrics and the evaluator stubbed."""
    scopes = MagicMock()
    scopes.configs.return_value = list(metrics)
    with (
        patch.object(test_execution, "MetricScopes", return_value=scopes) as scopes_class,
        patch.object(test_execution, "evaluator_for"),
        patch.object(test_execution, "endpoint_sdk_version", return_value=None),
        patch(
            "rhesis.backend.jobs.execution.evaluation.a_evaluate_test",
            AsyncMock(return_value=returns or {}),
        ) as evaluate,
    ):
        evaluate.scopes_class = scopes_class
        yield evaluate


async def _judge(test, conversation, project_id=None, test_set=None):
    return await test_execution._judge(
        MagicMock(), test, _endpoint(project_id), conversation, "org-1", "user-1", None, test_set
    )


@pytest.mark.asyncio
class TestJudge:
    async def test_judges_the_test_on_its_output(self):
        judged = {"accuracy": {"score": 0.9, "is_successful": True}}
        output = reply({"output": "4", "context": "doc"})
        with _judging(judged) as evaluate:
            metrics = await _judge(_one_message(), Conversation(output=output))

        _, configs, _, judged_output = evaluate.call_args.args
        assert configs == [{"name": "m1"}]
        assert judged_output == output
        # No test run: an in-place run's exchanges aren't checked for stamps.
        assert evaluate.call_args.kwargs["in_run"] is False
        assert metrics == judged

    async def test_the_resolved_contract_is_judged_against(self):
        resolved = ContractResolution({"required_criteria": ["Y"]}, True)
        with _judging() as evaluate:
            await _judge(
                _simulated(), Conversation(output=conversation([("Hi", "Hey")]), contract=resolved)
            )

        assert evaluate.call_args.kwargs["resolved"] is resolved

    async def test_the_sets_metrics_judge_when_a_set_is_given(self):
        test_set = SimpleNamespace(id=uuid4())
        with _judging() as evaluate:
            await _judge(_one_message(), Conversation(output=reply("4")), test_set=test_set)

        assert evaluate.scopes_class.call_args.kwargs["test_set"] is test_set

    async def test_no_metrics_is_no_verdict(self):
        with _judging(metrics=()) as evaluate:
            metrics = await _judge(_one_message(), Conversation(output=reply("4")))

        evaluate.assert_not_called()
        assert metrics == {}

    async def test_a_judge_failure_is_no_verdict(self):
        with _judging() as evaluate:
            evaluate.side_effect = RuntimeError("judge down")
            metrics = await _judge(_one_message(), Conversation(output=reply("4")))

        assert metrics == {}


class TestConversationDoneSignal:
    """The engine and an in-place run tell the trace-metrics cache a conversation is done."""

    @pytest.fixture(autouse=True)
    def judges(self):
        with patch(_JUDGES, return_value=True) as judges:
            yield judges

    def test_a_conversation_signals_its_trace_complete(self):
        output = conversation([("Hi", "Hey"), ("Bye", "Bye")], trace_id="a" * 32)
        with patch(_SIGNAL) as signal:
            signal_conversation_done(MagicMock(), output, "a" * 32, "proj", "org-1")

        signal.assert_called_once_with("a" * 32, "proj", "org-1")

    def test_a_lone_reply_signals_its_conversation_of_one_message(self):
        with patch(_SIGNAL) as signal:
            signal_conversation_done(MagicMock(), reply("4"), "a" * 32, "proj", "org-1")

        signal.assert_called_once_with("a" * 32, "proj", "org-1")

    def test_nothing_is_signalled_without_conversation_metrics(self, judges):
        judges.return_value = False
        with patch(_SIGNAL) as signal:
            signal_conversation_done(MagicMock(), reply("4"), "a" * 32, "proj", "org-1")

        signal.assert_not_called()

    def test_a_signal_failure_does_not_propagate(self):
        output = conversation([("Hi", "Hey"), ("Bye", "Bye")])
        with patch(_SIGNAL, side_effect=RuntimeError("redis down")):
            signal_conversation_done(MagicMock(), output, "a" * 32, "proj", "org-1")


@pytest.mark.asyncio
class TestOnlyScoreableOutputsAreJudged:
    """A play with nothing to judge reports Error: no metric runs, so none is paid for."""

    async def _execute(self, conversation):
        test = _simulated()
        with (
            patch.object(
                test_execution, "_prepare_execution", return_value=(MagicMock(), None, test)
            ),
            patch.object(test_execution, "get_endpoint", return_value=_endpoint()),
            patch.object(test_execution, "_converse", AsyncMock(return_value=conversation)),
            _judging() as judge,
            patch.object(test_execution, "dispatch_accrual"),
        ):
            result = await test_execution.execute_test_in_place(
                MagicMock(), {}, str(uuid4()), "org-1", "user-1"
            )
        return result, judge

    async def test_an_unscoreable_output_skips_every_metric(self):
        result, judge = await self._execute(Conversation(output=failed("no")))

        judge.assert_not_called()
        assert result["test_metrics"] is None

    async def test_a_conversation_penelope_stopped_early_is_not_scored(self):
        """#3014: Penelope ended the run with status "error"; its partial transcript isn't."""
        stopped = RunError(kind=ErrorKind.SIMULATION, message="Penelope stopped early.")
        output = conversation([("Hi", "Hey")], StopReason.ERROR, error=stopped)
        _, judge = await self._execute(Conversation(output=output))

        judge.assert_not_called()

    async def test_a_scoreable_output_is_judged(self):
        _, judge = await self._execute(Conversation(output=conversation([("Hi", "Hey")])))

        judge.assert_awaited_once()


@pytest.mark.asyncio
class TestPlayInOwnSession:
    """Concurrent plays (Explorer's suggestions) each get a tenant session and the set."""

    async def test_opens_a_session_and_passes_the_set(self):
        db = MagicMock()
        test_set = SimpleNamespace(id=uuid4())
        db.get.return_value = test_set

        @contextmanager
        def _session(*scope):
            assert scope == ("org-1", "user-1", "project-1")
            yield db

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables", _session),
            patch.object(
                test_execution, "execute_test_in_place", AsyncMock(return_value={"ok": 1})
            ) as play,
        ):
            result = await test_execution.play_in_own_session(
                {"messages": [{"role": "user", "content": "Hi"}]},
                "endpoint-1",
                "org-1",
                "user-1",
                test_set_id=str(test_set.id),
                project_id="project-1",
            )

        assert result == {"ok": 1}
        assert play.call_args.args[0] is db
        assert play.call_args.kwargs["test_set"] is test_set

    async def test_a_failed_play_rolls_its_session_back(self):
        exits = []

        @contextmanager
        def _session(*scope):
            try:
                yield MagicMock()
            except RuntimeError as e:
                exits.append(e)
                raise

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables", _session),
            patch.object(
                test_execution,
                "execute_test_in_place",
                AsyncMock(side_effect=RuntimeError("endpoint down")),
            ),
            pytest.raises(RuntimeError, match="endpoint down"),
        ):
            await test_execution.play_in_own_session({}, "endpoint-1", "org-1", "user-1")

        assert [str(e) for e in exits] == ["endpoint down"]
