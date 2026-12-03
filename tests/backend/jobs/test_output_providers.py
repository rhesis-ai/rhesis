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
    TestResultOutput,
    TraceOutput,
    get_provider_metadata,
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
        """TestOutput defaults: execution_time=0, metrics={}, source='live', scoreable."""
        output = TestOutput(response={"output": "hello"})
        assert output.response == {"output": "hello"}
        assert output.execution_time == 0.0
        assert output.metrics == {}
        assert output.source == "live"
        assert output.scoreable is True

    def test_custom_values(self):
        """TestOutput accepts custom values for all fields."""
        output = TestOutput(
            response={"output": "hello"},
            execution_time=42.5,
            metrics={"accuracy": 0.9},
            source="test_result",
            scoreable=False,
        )
        assert output.execution_time == 42.5
        assert output.metrics == {"accuracy": 0.9}
        assert output.source == "test_result"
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
        assert output.source == "live"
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
    async def test_runs_penelope_and_returns_output_with_metrics(self):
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

        assert output.metrics == {"goal_achieved": True}
        assert output.scoreable is True
        assert "metrics" not in output.response
        assert output.source == "live"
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
        assert output.metrics == {}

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
        assert output.metrics == {}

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


# ============================================================================
# TestResultOutput tests
# ============================================================================


class TestTestResultOutput:
    """Tests for the TestResultOutput provider (re-scoring)."""

    def test_rejects_invalid_uuid_in_constructor(self):
        """TestResultOutput raises ValueError for non-UUID reference_test_run_id."""
        with pytest.raises(ValueError):
            TestResultOutput(reference_test_run_id="not-a-uuid")

    @pytest.mark.asyncio
    async def test_rejects_invalid_uuid_test_id(self):
        """TestResultOutput raises ValueError for non-UUID test_id in get_output."""
        run_id = str(uuid4())
        provider = TestResultOutput(reference_test_run_id=run_id)
        with pytest.raises(ValueError):
            await provider.get_output(
                db=MagicMock(),
                test_id="not-a-uuid",
            )

    @pytest.mark.asyncio
    async def test_loads_stored_output(self):
        """TestResultOutput loads output from stored TestResult via CRUD."""
        run_id = str(uuid4())
        test_id = str(uuid4())
        mock_result = MagicMock()
        mock_result.test_output = {"output": "stored response"}

        with patch(
            "rhesis.backend.jobs.execution.executors.output_providers.test_result_crud.get_test_results",
            return_value=[mock_result],
        ):
            provider = TestResultOutput(reference_test_run_id=run_id)
            output = await provider.get_output(
                db=MagicMock(),
                test_id=test_id,
                organization_id="org-1",
                user_id="user-1",
            )

        assert isinstance(output, TestOutput)
        assert output.response == {"output": "stored response"}
        assert output.execution_time == 0
        assert output.source == "test_result"

    @pytest.mark.asyncio
    async def test_raises_when_no_stored_output(self):
        """TestResultOutput raises ValueError when no stored output is found."""
        run_id = str(uuid4())
        test_id = str(uuid4())
        with patch(
            "rhesis.backend.jobs.execution.executors.output_providers.test_result_crud.get_test_results",
            return_value=[],
        ):
            provider = TestResultOutput(reference_test_run_id=run_id)
            with pytest.raises(ValueError, match="No stored output"):
                await provider.get_output(
                    db=MagicMock(),
                    test_id=test_id,
                    organization_id="org-1",
                )

    @pytest.mark.asyncio
    async def test_raises_when_output_is_none(self):
        """TestResultOutput raises ValueError when test_output is None."""
        run_id = str(uuid4())
        test_id = str(uuid4())
        mock_result = MagicMock()
        mock_result.test_output = None

        with patch(
            "rhesis.backend.jobs.execution.executors.output_providers.test_result_crud.get_test_results",
            return_value=[mock_result],
        ):
            provider = TestResultOutput(reference_test_run_id=run_id)
            with pytest.raises(ValueError, match="No stored output"):
                await provider.get_output(
                    db=MagicMock(),
                    test_id=test_id,
                )

    @pytest.mark.asyncio
    async def test_odata_filter_string(self):
        """TestResultOutput builds the correct OData filter for multi-tenant safe lookup."""
        run_id = str(uuid4())
        test_id = str(uuid4())
        mock_result = MagicMock()
        mock_result.test_output = {"output": "ok"}

        with patch(
            "rhesis.backend.jobs.execution.executors.output_providers.test_result_crud.get_test_results",
            return_value=[mock_result],
        ) as mock_get:
            provider = TestResultOutput(reference_test_run_id=run_id)
            await provider.get_output(
                db=MagicMock(),
                test_id=test_id,
                organization_id="org-1",
                user_id="user-1",
            )

        call_kwargs = mock_get.call_args
        filter_arg = call_kwargs.kwargs.get("filter") or call_kwargs[1].get("filter")
        if filter_arg is None:
            # positional args
            filter_arg = call_kwargs[0][2] if len(call_kwargs[0]) > 2 else None
        assert run_id in str(filter_arg)
        assert test_id in str(filter_arg)


# ============================================================================
# TraceOutput tests
# ============================================================================


def _make_span(
    *,
    parent_span_id=None,
    span_name="test_span",
    attributes=None,
    events=None,
):
    """Helper to create a mock trace span."""
    span = MagicMock()
    span.parent_span_id = parent_span_id
    span.span_name = span_name
    span.attributes = attributes or {}
    span.events = events or []
    return span


class TestTraceOutput:
    """Tests for the TraceOutput provider (single-turn trace evaluation)."""

    # ------------------------------------------------------------------
    # get_output integration
    # ------------------------------------------------------------------

    @pytest.mark.asyncio
    async def test_raises_when_no_traces(self):
        """TraceOutput raises ValueError when no traces are found."""
        with patch(
            "rhesis.backend.jobs.execution.executors.output_providers.get_trace_by_id",
            return_value=[],
        ):
            provider = TraceOutput(trace_id="trace-missing")
            with pytest.raises(ValueError, match="No traces found"):
                await provider.get_output(
                    db=MagicMock(),
                    organization_id="org-1",
                )

    @pytest.mark.asyncio
    async def test_passes_project_id(self):
        """TraceOutput passes project_id to get_trace_by_id."""
        root = _make_span(
            attributes={"gen_ai.completion": "response"},
            span_name="test",
        )

        with patch(
            "rhesis.backend.jobs.execution.executors.output_providers.get_trace_by_id",
            return_value=[root],
        ) as mock_get:
            provider = TraceOutput(trace_id="t-1", project_id="proj-99")
            await provider.get_output(
                db=MagicMock(),
                organization_id="org-1",
            )

        mock_get.assert_called_once()
        call_kwargs = mock_get.call_args.kwargs
        assert call_kwargs["trace_id"] == "t-1"
        assert call_kwargs["project_id"] == "proj-99"

    @pytest.mark.asyncio
    async def test_returns_trace_source(self):
        """TraceOutput returns source='trace' and execution_time=0."""
        root = _make_span(
            attributes={"ai.agent.input": "hi", "ai.agent.output": "hey"},
        )

        with patch(
            "rhesis.backend.jobs.execution.executors.output_providers.get_trace_by_id",
            return_value=[root],
        ):
            provider = TraceOutput(trace_id="t-1")
            output = await provider.get_output(db=MagicMock(), organization_id="org-1")

        assert isinstance(output, TestOutput)
        assert output.source == "trace"
        assert output.execution_time == 0

    # ------------------------------------------------------------------
    # _find_root_span
    # ------------------------------------------------------------------

    def test_find_root_span_returns_span_with_null_parent(self):
        """Root span is the one with parent_span_id=None."""
        child = _make_span(parent_span_id="abc123", span_name="child")
        root = _make_span(parent_span_id=None, span_name="root")
        provider = TraceOutput(trace_id="t-1")

        assert provider._find_root_span([child, root]) is root

    def test_find_root_span_returns_empty_string_parent(self):
        """Root span also matches parent_span_id='' (empty string)."""
        child = _make_span(parent_span_id="abc123", span_name="child")
        root = _make_span(parent_span_id="", span_name="root")
        provider = TraceOutput(trace_id="t-1")

        assert provider._find_root_span([child, root]) is root

    def test_find_root_span_falls_back_to_first(self):
        """When no span has null parent_span_id, first span is used."""
        s1 = _make_span(parent_span_id="aaa", span_name="first")
        s2 = _make_span(parent_span_id="bbb", span_name="second")
        provider = TraceOutput(trace_id="t-1")

        assert provider._find_root_span([s1, s2]) is s1

    # ------------------------------------------------------------------
    # Event-based extraction (highest priority)
    # ------------------------------------------------------------------

    def test_extracts_from_agent_events(self):
        """Agent-level events (ai.agent.input/output) are extracted."""
        root = _make_span(
            events=[
                {
                    "name": "ai.agent.input",
                    "attributes": {"ai.agent.input": "user question"},
                },
                {
                    "name": "ai.agent.output",
                    "attributes": {"ai.agent.output": "agent answer"},
                },
            ],
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "user question"
        assert response["output"] == "agent answer"

    def test_extracts_from_llm_events(self):
        """LLM-level events (ai.prompt/ai.completion) are extracted."""
        root = _make_span(
            events=[
                {
                    "name": "ai.prompt",
                    "attributes": {
                        "ai.prompt.role": "user",
                        "ai.prompt.content": "What is AI?",
                    },
                },
                {
                    "name": "ai.completion",
                    "attributes": {
                        "ai.completion.content": "AI is ...",
                    },
                },
            ],
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "What is AI?"
        assert response["output"] == "AI is ..."

    def test_agent_events_take_priority_over_llm_events(self):
        """When both agent and LLM events exist, agent wins."""
        root = _make_span(
            events=[
                {
                    "name": "ai.agent.input",
                    "attributes": {"ai.agent.input": "agent in"},
                },
                {
                    "name": "ai.prompt",
                    "attributes": {
                        "ai.prompt.content": "llm prompt",
                    },
                },
                {
                    "name": "ai.agent.output",
                    "attributes": {
                        "ai.agent.output": "agent out",
                    },
                },
                {
                    "name": "ai.completion",
                    "attributes": {
                        "ai.completion.content": "llm completion",
                    },
                },
            ],
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "agent in"
        assert response["output"] == "agent out"

    # ------------------------------------------------------------------
    # Attribute-based extraction (fallback)
    # ------------------------------------------------------------------

    def test_extracts_from_agent_attributes(self):
        """Agent-level attributes are used when no events are present."""
        root = _make_span(
            attributes={
                "ai.agent.input": "attr input",
                "ai.agent.output": "attr output",
            },
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "attr input"
        assert response["output"] == "attr output"

    def test_extracts_from_function_attributes(self):
        """function.kwargs / function.result are used as fallback."""
        root = _make_span(
            attributes={
                "function.kwargs": '{"query": "test"}',
                "function.result": '{"answer": "42"}',
            },
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == '{"query": "test"}'
        assert response["output"] == '{"answer": "42"}'

    def test_extracts_from_legacy_gen_ai_attributes(self):
        """Legacy gen_ai.prompt / gen_ai.completion work as last resort."""
        root = _make_span(
            attributes={
                "gen_ai.prompt": "What is AI?",
                "gen_ai.completion": "AI is ...",
            },
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "What is AI?"
        assert response["output"] == "AI is ..."

    def test_attribute_priority_order(self):
        """Agent attrs take priority over function attrs and legacy."""
        root = _make_span(
            attributes={
                "ai.agent.input": "agent",
                "function.kwargs": "func",
                "gen_ai.prompt": "legacy",
                "ai.agent.output": "agent out",
                "function.result": "func out",
                "gen_ai.completion": "legacy out",
            },
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "agent"
        assert response["output"] == "agent out"

    # ------------------------------------------------------------------
    # Mixed event + attribute scenarios
    # ------------------------------------------------------------------

    def test_events_take_priority_over_attributes(self):
        """Events are checked before attributes."""
        root = _make_span(
            events=[
                {
                    "name": "ai.agent.input",
                    "attributes": {"ai.agent.input": "event input"},
                },
                {
                    "name": "ai.agent.output",
                    "attributes": {
                        "ai.agent.output": "event output",
                    },
                },
            ],
            attributes={
                "ai.agent.input": "attr input",
                "ai.agent.output": "attr output",
            },
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "event input"
        assert response["output"] == "event output"

    def test_event_input_with_attr_output(self):
        """Input from events, output falls back to attributes."""
        root = _make_span(
            events=[
                {
                    "name": "ai.prompt",
                    "attributes": {
                        "ai.prompt.content": "event prompt",
                    },
                },
            ],
            attributes={
                "gen_ai.completion": "attr completion",
            },
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "event prompt"
        assert response["output"] == "attr completion"

    # ------------------------------------------------------------------
    # Last-resort fallback
    # ------------------------------------------------------------------

    def test_fallback_to_span_name_and_empty_output(self):
        """When no events or attributes, uses span_name and empty output."""
        root = _make_span(
            span_name="my_endpoint_call",
            attributes={},
            events=[],
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "my_endpoint_call"
        assert response["output"] == ""

    # ------------------------------------------------------------------
    # Root span selection with multiple spans
    # ------------------------------------------------------------------

    def test_uses_root_span_not_child_spans(self):
        """Only the root span's events/attributes are used."""
        root = _make_span(
            parent_span_id=None,
            events=[
                {
                    "name": "ai.agent.input",
                    "attributes": {"ai.agent.input": "root input"},
                },
                {
                    "name": "ai.agent.output",
                    "attributes": {
                        "ai.agent.output": "root output",
                    },
                },
            ],
        )
        child = _make_span(
            parent_span_id="root-span-id",
            events=[
                {
                    "name": "ai.prompt",
                    "attributes": {
                        "ai.prompt.content": "child prompt",
                    },
                },
                {
                    "name": "ai.completion",
                    "attributes": {
                        "ai.completion.content": "child completion",
                    },
                },
            ],
        )
        provider = TraceOutput(trace_id="t-1")
        # Child comes first in the list (ordered by start_time)
        response = provider._build_response_from_traces([child, root])

        assert response["input"] == "root input"
        assert response["output"] == "root output"

    # ------------------------------------------------------------------
    # Edge cases
    # ------------------------------------------------------------------

    def test_empty_events_list(self):
        """Empty events list falls through to attributes."""
        root = _make_span(
            events=[],
            attributes={"function.kwargs": "input", "function.result": "output"},
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        assert response["input"] == "input"
        assert response["output"] == "output"

    def test_event_with_missing_attributes(self):
        """Events with missing attribute keys are skipped."""
        root = _make_span(
            events=[
                {"name": "ai.prompt", "attributes": {}},
                {
                    "name": "ai.completion",
                    "attributes": {
                        "ai.completion.content": "the answer",
                    },
                },
            ],
            attributes={"gen_ai.prompt": "fallback input"},
        )
        provider = TraceOutput(trace_id="t-1")
        response = provider._build_response_from_traces([root])

        # Input: event had empty ai.prompt.content (None), so falls to attrs
        assert response["input"] == "fallback input"
        assert response["output"] == "the answer"


# ============================================================================
# get_provider_metadata tests
# ============================================================================


class TestGetProviderMetadata:
    """Tests for the get_provider_metadata helper function."""

    def test_returns_none_for_live_output(self):
        """LiveOutput returns None metadata."""
        assert get_provider_metadata(LiveOutput(model="gpt-4")) is None

    def test_returns_none_for_none_provider(self):
        """None provider (live execution) returns None metadata."""
        assert get_provider_metadata(None) is None

    def test_rescore_metadata(self):
        """TestResultOutput returns source='rescore' and reference_test_run_id."""
        run_id = str(uuid4())
        provider = TestResultOutput(reference_test_run_id=run_id)
        meta = get_provider_metadata(provider)

        assert meta is not None
        assert meta["source"] == "rescore"
        assert meta["reference_test_run_id"] == run_id

    def test_trace_metadata(self):
        """TraceOutput returns source='trace' and trace_id."""
        provider = TraceOutput(trace_id="trace-xyz")
        meta = get_provider_metadata(provider)

        assert meta is not None
        assert meta["source"] == "trace"
        assert meta["trace_id"] == "trace-xyz"
        assert "project_id" not in meta

    def test_trace_metadata_with_project_id(self):
        """TraceOutput includes project_id when set."""
        provider = TraceOutput(trace_id="t-1", project_id="proj-99")
        meta = get_provider_metadata(provider)

        assert meta["source"] == "trace"
        assert meta["trace_id"] == "t-1"
        assert meta["project_id"] == "proj-99"
