"""
Tests for output providers (OutputProvider implementations).

- LiveOutput: the test's conversation with its endpoint, Penelope included when it simulates
- TestResultOutput: re-scoring from stored TestResult
- TraceOutput: evaluation from stored single-turn traces (root span)
"""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.constants import (
    CONVERSATION_SUMMARY_KEY,
    NO_EXECUTION_MODEL_ERROR,
    PENELOPE_MESSAGE_KEY,
    TARGET_RESPONSE_KEY,
)
from rhesis.backend.jobs.execution.executors.output_providers import (
    ContractResolution,
    LiveOutput,
    OutputProvider,
    TestOutput,
    resolve_contract,
)
from rhesis.sdk.spec import Expect, Simulation, TestSpec, Turn

_INTERPRETATION_SERVICE = "rhesis.backend.app.services.test_interpretation"
_PROVIDERS = "rhesis.backend.jobs.execution.executors.output_providers"
# resolve_contract calls the real interpretation service, which would resolve a real default
# model and make a live LLM call; every simulated LiveOutput test patches it.
_RESOLVE_CONTRACT = f"{_PROVIDERS}.resolve_contract"

# ============================================================================
# TestOutput dataclass tests
# ============================================================================


class TestTestOutput:
    """Tests for the TestOutput dataclass."""

    def test_default_values(self):
        """TestOutput defaults: execution_time=0, scoreable."""
        output = TestOutput(response={"output": "hello"})
        assert output.response == {"output": "hello"}
        assert output.execution_time == 0.0
        assert output.scoreable is True

    def test_custom_values(self):
        """TestOutput accepts custom values for all fields."""
        output = TestOutput(
            response={"output": "hello"},
            execution_time=42.5,
            scoreable=False,
        )
        assert output.execution_time == 42.5
        assert output.scoreable is False


# ============================================================================
# OutputProvider ABC tests
# ============================================================================


class TestOutputProviderABC:
    """Tests for the OutputProvider abstract base class."""

    def test_cannot_instantiate(self):
        """OutputProvider is abstract and cannot be instantiated directly."""
        with pytest.raises(TypeError):
            OutputProvider()

    def test_subclass_must_implement_get_output(self):
        """A subclass that doesn't implement get_output cannot be instantiated."""

        class IncompleteProvider(OutputProvider):
            pass

        with pytest.raises(TypeError):
            IncompleteProvider()


# ============================================================================
# LiveOutput tests
# ============================================================================


def _test(spec: TestSpec, test_parameters=None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(), test_metadata=None, test_parameters=test_parameters, **spec_columns(spec)
    )


def _one_turn(text: str = "What is 2+2?") -> SimpleNamespace:
    return _test(TestSpec(turns=[Turn(input=text)]))


def _simulated(goal: str = "Greet the user") -> SimpleNamespace:
    return _test(TestSpec(simulation=Simulation(max_turns=3), expect=Expect(goal=goal)))


def _endpoint() -> Endpoint:
    return Endpoint(
        id=uuid4(),
        name="ep",
        url="https://ep.example.com",
        connection_type="REST",
        project_id=uuid4(),
        organization_id=uuid4(),
    )


@contextmanager
def _live(*responses, endpoint=None):
    """LiveOutput with the endpoint lookup, files and trace writes stubbed; yields the
    endpoint service so a test can read what was sent."""
    service = MagicMock()
    service.invoke_endpoint = AsyncMock(side_effect=list(responses) or [{"output": "ok"}])
    with (
        patch(
            "rhesis.backend.app.crud.endpoint.get_endpoint",
            return_value=endpoint or _endpoint(),
        ),
        patch("rhesis.backend.jobs.execution.executors.data.load_test_files", return_value=[]),
        patch("rhesis.backend.app.services.invokers.tracing.persist_deferred_trace") as persist,
        patch(
            "rhesis.backend.jobs.execution.penelope_target.get_endpoint_service",
            return_value=service,
        ),
    ):
        service.persist = persist
        yield service


async def _get_output(provider, test, **kwargs):
    return await provider.get_output(
        db=MagicMock(),
        test=test,
        endpoint_id=str(uuid4()),
        organization_id="org-1",
        user_id="user-1",
        **kwargs,
    )


class TestLiveOutputOneTurn:
    """A one-turn test keeps the endpoint's own response as its output."""

    @pytest.mark.asyncio
    async def test_invokes_endpoint_and_returns_output(self):
        with _live({"output": "hello world"}) as service:
            output = await _get_output(LiveOutput(), _one_turn())

        assert isinstance(output, TestOutput)
        assert output.response["output"] == "hello world"
        assert output.execution_time >= 0
        assert output.scoreable is True
        service.invoke_endpoint.assert_awaited_once()
        assert service.invoke_endpoint.await_args.kwargs["input_data"]["input"] == "What is 2+2?"

    @pytest.mark.asyncio
    async def test_passes_test_execution_context_with_the_turn(self):
        ctx = {"test_run_id": "run-1", "test_id": "test-1"}
        with (
            _live({"output": "ok"}) as service,
            patch(f"{_PROVIDERS}._load_run_params", return_value={}),
        ):
            await _get_output(LiveOutput(), _one_turn(), test_execution_context=ctx)

        sent = service.invoke_endpoint.await_args.kwargs["test_execution_context"]
        assert sent == {**ctx, "turn_index": 0, "turn_source": "script"}

    @pytest.mark.asyncio
    async def test_unknown_endpoint_raises(self):
        with (
            _live(),
            patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=None),
        ):
            with pytest.raises(ValueError, match="not found"):
                await _get_output(LiveOutput(), _one_turn())

    @pytest.mark.asyncio
    async def test_deferred_traces_are_written(self):
        deferred = MagicMock(trace_id="a" * 32)
        with _live({"output": "ok", "_deferred_trace": deferred}) as service:
            await _get_output(LiveOutput(), _one_turn())

        assert [c.args[1] for c in service.persist.call_args_list] == [deferred]


class TestLiveOutputRetry:
    """Sequential runs retry a flaky endpoint the way batch runs do."""

    async def _get_output(self, *results, attempts=None):
        from rhesis.backend.jobs.execution.batch import retry as retry_module

        with (
            _live(*results) as service,
            patch.object(retry_module, "wait_exponential_jitter", lambda **_: lambda _s: 0),
        ):
            output = await _get_output(LiveOutput(invoke_attempts=attempts), _one_turn("hi"))
        return output, service.invoke_endpoint.await_count

    @pytest.mark.asyncio
    async def test_transient_failure_is_retried(self):
        from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse

        unavailable = ErrorResponse(
            error_type="http_error", output="busy", message="HTTP 503", status_code=503
        )
        output, calls = await self._get_output(unavailable, {"output": "ok"})
        assert calls == 2
        assert output.response["output"] == "ok"

    @pytest.mark.asyncio
    async def test_one_attempt_when_a_client_is_waiting(self):
        """In-place execution answers an HTTP request; retry waits would outlast it."""
        from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse

        unavailable = ErrorResponse(
            error_type="http_error", output="busy", message="HTTP 503", status_code=503
        )
        output, calls = await self._get_output(unavailable, {"output": "ok"}, attempts=1)
        assert calls == 1
        # A transient failure comes back as the result: there are no recovery rounds here.
        assert output.response["status_code"] == 503
        assert output.scoreable is False

    @pytest.mark.asyncio
    async def test_call_timeout_is_reported_once(self):
        from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse

        timed_out = ErrorResponse(
            error_type="call_timeout",
            output="api.example.com did not finish within 30 seconds.",
            message="timed out",
        )
        output, calls = await self._get_output(timed_out)
        assert calls == 1
        assert "did not finish within 30 seconds" in str(output.response)
        assert output.scoreable is False


class TestLoadRunParams:
    """Tests for _load_run_params helper."""

    def test_returns_empty_dict_when_no_context(self):
        from rhesis.backend.jobs.execution.executors.output_providers import (
            _load_run_params,
        )

        assert _load_run_params(MagicMock(), None) == {}

    def test_returns_empty_dict_when_no_test_run_id(self):
        from rhesis.backend.jobs.execution.executors.output_providers import (
            _load_run_params,
        )

        assert _load_run_params(MagicMock(), {"test_id": "t1"}) == {}

    def test_loads_params_from_test_run_config(self):
        from rhesis.backend.jobs.execution.executors.output_providers import (
            _load_run_params,
        )

        run_id = str(uuid4())
        mock_run = MagicMock()
        mock_run.run_config = {"parameters": {"model": "gpt-4o", "temperature": 0.9}}

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_run

        result = _load_run_params(mock_db, {"test_run_id": run_id})

        assert result == {"model": "gpt-4o", "temperature": 0.9}

    def test_returns_empty_dict_when_run_has_no_params(self):
        from rhesis.backend.jobs.execution.executors.output_providers import (
            _load_run_params,
        )

        mock_run = MagicMock()
        mock_run.run_config = {"parameter_experiment_id": "exp-1"}

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = mock_run

        result = _load_run_params(mock_db, {"test_run_id": str(uuid4())})

        assert result == {}

    def test_returns_empty_dict_when_run_not_found(self):
        from rhesis.backend.jobs.execution.executors.output_providers import (
            _load_run_params,
        )

        mock_db = MagicMock()
        mock_db.query.return_value.filter.return_value.first.return_value = None

        result = _load_run_params(mock_db, {"test_run_id": str(uuid4())})

        assert result == {}


class TestLiveOutputParamsInjection:
    """Run parameters and the test's own parameters reach every send."""

    @pytest.mark.asyncio
    async def test_injects_params_into_input_data(self):
        expected = {"model": "gpt-4o", "temperature": 0.5}
        with _live({"output": "ok"}) as service:
            await _get_output(LiveOutput(), _one_turn("hello"), params=expected)

        input_data = service.invoke_endpoint.await_args.kwargs["input_data"]
        assert input_data["experiment_parameters"] == expected
        assert input_data["params"] == expected
        assert input_data["input"] == "hello"

    @pytest.mark.asyncio
    async def test_loads_params_from_test_run_when_not_provided(self):
        run_params = {"model": "claude-3", "max_tokens": 1024}
        ctx = {"test_run_id": "run-42", "test_id": "test-1"}
        with (
            _live({"output": "ok"}) as service,
            patch(f"{_PROVIDERS}._load_run_params", return_value=run_params) as mock_load,
        ):
            await _get_output(LiveOutput(), _one_turn(), test_execution_context=ctx)

        mock_load.assert_called_once()
        input_data = service.invoke_endpoint.await_args.kwargs["input_data"]
        assert input_data["experiment_parameters"] == run_params
        assert input_data["params"] == run_params

    @pytest.mark.asyncio
    async def test_no_params_key_when_empty(self):
        with (
            _live({"output": "ok"}) as service,
            patch(f"{_PROVIDERS}._load_run_params", return_value={}),
        ):
            await _get_output(LiveOutput(), _one_turn())

        input_data = service.invoke_endpoint.await_args.kwargs["input_data"]
        assert "experiment_parameters" not in input_data
        assert "params" not in input_data

    @pytest.mark.asyncio
    async def test_test_parameters_are_sent(self):
        test = _test(TestSpec(turns=[Turn(input="hi")]), test_parameters={"tone": "formal"})
        with _live({"output": "ok"}) as service:
            await _get_output(LiveOutput(), test, params={})

        input_data = service.invoke_endpoint.await_args.kwargs["input_data"]
        assert input_data["test_parameters"] == {"tone": "formal"}


# ============================================================================
# resolve_contract tests
# ============================================================================


class TestResolveContract:
    """Tests for resolve_contract -- shared by the live and batch paths."""

    def test_usable_contract_is_returned_as_a_plain_dict(self):
        mock_contract = MagicMock()
        mock_contract.model_dump.return_value = {"prohibited_criteria": ["X"]}

        with (
            patch(f"{_INTERPRETATION_SERVICE}.ensure_contract", return_value=mock_contract),
            patch(f"{_INTERPRETATION_SERVICE}.contract_usability", return_value=(True, "")),
        ):
            contract, usable, reason = resolve_contract(MagicMock(), _simulated(), "user-1")

        assert usable is True
        assert contract == {"prohibited_criteria": ["X"]}

    def test_unusable_contract_returns_none_and_false(self):
        with (
            patch(f"{_INTERPRETATION_SERVICE}.ensure_contract", return_value=MagicMock()),
            patch(
                f"{_INTERPRETATION_SERVICE}.contract_usability",
                return_value=(False, "too ambiguous"),
            ),
        ):
            contract, usable, reason = resolve_contract(MagicMock(), _simulated(), "user-1")

        assert contract is None
        assert usable is False
        assert reason == "too ambiguous"

    def test_the_run_model_interprets(self):
        model = MagicMock()
        with (
            patch(f"{_INTERPRETATION_SERVICE}.ensure_contract", return_value=MagicMock()) as ensure,
            patch(f"{_INTERPRETATION_SERVICE}.contract_usability", return_value=(True, "")),
        ):
            resolve_contract(MagicMock(), _simulated(), "user-1", model)

        assert ensure.call_args.kwargs["model"] is model

    def test_a_test_that_does_not_simulate_has_nothing_to_interpret(self):
        """It scores without a contract rather than reporting Error."""
        with patch(f"{_INTERPRETATION_SERVICE}.ensure_contract") as ensure:
            contract, usable, reason = resolve_contract(MagicMock(), _one_turn(), "user-1")

        assert contract is None
        assert usable is True
        ensure.assert_not_called()


# ============================================================================
# LiveOutput with a simulation
# ============================================================================


def _penelope(summary=None, metrics=None):
    result = MagicMock()
    result.model_dump.return_value = {
        CONVERSATION_SUMMARY_KEY: summary or [],
        "metrics": metrics or {},
    }
    agent = MagicMock()
    agent.a_execute_test = AsyncMock(return_value=result)
    agent_class = MagicMock(return_value=agent)
    return agent_class, agent


class TestLiveOutputSimulation:
    @pytest.mark.asyncio
    async def test_runs_penelope_and_drops_her_goal_verdict(self):
        agent_class, agent = _penelope(
            [{PENELOPE_MESSAGE_KEY: "Hi", TARGET_RESPONSE_KEY: "Hello"}],
            {"goal_achieved": True},
        )
        # An already-resolved BaseLLM-shaped stand-in: a string would build a real model.
        with (
            _live(),
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution(None, True)),
            patch("rhesis.penelope.PenelopeAgent", agent_class),
        ):
            output = await _get_output(LiveOutput(model=MagicMock()), _simulated())

        assert output.scoreable is True
        assert "metrics" not in output.response
        kwargs = agent.a_execute_test.await_args.kwargs
        assert kwargs["goal"] == "Greet the user"
        assert kwargs["max_turns"] == 3
        assert kwargs["history"] == []

    @pytest.mark.asyncio
    async def test_no_execution_model_does_not_start_penelope(self):
        """Penelope would build its own default: not the run's model, and unstamped."""
        with (
            _live() as service,
            patch(_RESOLVE_CONTRACT) as resolve,
            patch("rhesis.penelope.PenelopeAgent") as agent_class,
        ):
            output = await _get_output(LiveOutput(model=None), _simulated())

        agent_class.assert_not_called()
        resolve.assert_not_called()
        service.invoke_endpoint.assert_not_awaited()
        assert output.response == {"status": "error", "error": NO_EXECUTION_MODEL_ERROR}
        assert output.scoreable is False

    @pytest.mark.asyncio
    async def test_a_test_that_does_not_simulate_builds_no_penelope(self):
        with _live(), patch("rhesis.penelope.PenelopeAgent") as agent_class:
            await _get_output(LiveOutput(model=MagicMock()), _one_turn())

        agent_class.assert_not_called()

    @pytest.mark.asyncio
    async def test_resolved_contract_is_passed_to_penelope(self):
        agent_class, agent = _penelope()
        resolved = {"prohibited_criteria": ["Disclose PII"]}
        with (
            _live(),
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution(resolved, True)),
            patch("rhesis.penelope.PenelopeAgent", agent_class),
        ):
            output = await _get_output(LiveOutput(model=MagicMock()), _simulated())

        assert agent.a_execute_test.await_args.kwargs["contract"] == resolved
        assert output.scoreable is True

    @pytest.mark.asyncio
    async def test_unusable_contract_does_not_run_the_conversation(self):
        """Every verdict would be discarded, so running it would only bill the org."""
        agent_class, agent = _penelope()
        evaluation_model = MagicMock()
        with (
            _live() as service,
            patch(
                _RESOLVE_CONTRACT, return_value=ContractResolution(None, False, "too ambiguous")
            ) as resolve,
            patch("rhesis.penelope.PenelopeAgent", agent_class),
        ):
            provider = LiveOutput(model=MagicMock(), evaluation_model=evaluation_model)
            output = await _get_output(provider, _simulated())

        agent.a_execute_test.assert_not_awaited()
        service.invoke_endpoint.assert_not_awaited()
        assert output.scoreable is False
        # The run's own evaluation model interprets, and the result says why it couldn't.
        assert resolve.call_args.args[3] is evaluation_model
        assert "too ambiguous" in output.response["error"]
        assert output.response["status"] == "error"

    @pytest.mark.asyncio
    async def test_string_model_is_stamped_before_penelope_receives_it(self):
        """Penelope's own string branch would build a model with no usage provenance."""
        agent_class, _ = _penelope()
        stamped_model = MagicMock()
        with (
            _live(),
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution(None, True)),
            patch(
                "rhesis.backend.app.utils.user_model_utils.ensure_language_model",
                return_value=stamped_model,
            ) as mock_ensure,
            patch("rhesis.penelope.PenelopeAgent", agent_class),
        ):
            await _get_output(LiveOutput(model="vertex_ai/gemini-2.5-flash"), _simulated())

        mock_ensure.assert_called_once_with("vertex_ai/gemini-2.5-flash")
        agent_class.assert_called_once_with(model=stamped_model)
