"""Tests for preflight check service."""

import asyncio
import threading
import time
from contextlib import ExitStack, asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.app.models.metric import Metric
from rhesis.backend.app.schemas.preflight import PreflightCheckStatus
from rhesis.backend.app.services.endpoint_report import endpoint_capabilities
from rhesis.backend.app.services.preflight import (
    CHECK_ENDPOINT_CONNECTIVITY,
    CHECK_EVALUATION_MODEL,
    CHECK_EXECUTION_MODEL,
    CHECK_METRIC_COMPATIBILITY,
    CHECK_METRIC_FUNCTIONALITY,
    CHECK_REQUIREMENT_METRIC_COVERAGE,
    CHECK_TEST_SET_NOT_EMPTY,
    LABELS,
    compute_summary,
)
from rhesis.backend.app.services.preflight.utils import (
    PreflightDbGate,
    _apply_test_set_fields,
    _make_composite_key,
    _make_result,
)
from rhesis.backend.app.utils.model_errors import MODEL_NOT_CONFIGURED
from tests.backend._helpers import records_thread as _records_thread

_CHECKS = "rhesis.backend.app.services.preflight.checks"


def _off_loop(session) -> PreflightDbGate:
    """Wrap a mock session the way the orchestrator does.

    The checks take a :class:`PreflightDbGate`, not a Session: every query they run goes
    through it into a worker thread. The mock session underneath is unchanged, so
    ``db.query...`` setups and assertions still work.
    """
    return PreflightDbGate(session)


class TestConstants:
    def test_all_checks_have_labels(self):
        all_checks = [
            CHECK_ENDPOINT_CONNECTIVITY,
            CHECK_EVALUATION_MODEL,
            CHECK_EXECUTION_MODEL,
            CHECK_REQUIREMENT_METRIC_COVERAGE,
            CHECK_METRIC_COMPATIBILITY,
            CHECK_METRIC_FUNCTIONALITY,
            CHECK_TEST_SET_NOT_EMPTY,
        ]
        for check_id in all_checks:
            assert check_id in LABELS, f"Missing label for {check_id}"
            assert isinstance(LABELS[check_id], str)
            assert len(LABELS[check_id]) > 0


class TestCompositeKey:
    def test_shared_check_no_test_set(self):
        assert _make_composite_key(CHECK_ENDPOINT_CONNECTIVITY) == CHECK_ENDPOINT_CONNECTIVITY

    def test_shared_check_ignores_test_set_id(self):
        ts_id = str(uuid4())
        assert (
            _make_composite_key(CHECK_ENDPOINT_CONNECTIVITY, ts_id) == CHECK_ENDPOINT_CONNECTIVITY
        )

    def test_per_test_set_check_with_id(self):
        ts_id = str(uuid4())
        result = _make_composite_key(CHECK_TEST_SET_NOT_EMPTY, ts_id)
        assert result == f"{CHECK_TEST_SET_NOT_EMPTY}:{ts_id}"

    def test_per_test_set_check_without_id(self):
        assert _make_composite_key(CHECK_TEST_SET_NOT_EMPTY) == CHECK_TEST_SET_NOT_EMPTY


class TestMakeResult:
    def test_basic_result(self):
        result = _make_result(CHECK_ENDPOINT_CONNECTIVITY, PreflightCheckStatus.PASSED)
        assert result.check_id == CHECK_ENDPOINT_CONNECTIVITY
        assert result.label == LABELS[CHECK_ENDPOINT_CONNECTIVITY]
        assert result.status == PreflightCheckStatus.PASSED
        assert result.message is None
        assert result.detail is None

    def test_result_with_message_and_detail(self):
        result = _make_result(
            CHECK_EVALUATION_MODEL,
            PreflightCheckStatus.FAILED,
            "Model not configured",
            "Set up an evaluation model in settings.",
        )
        assert result.status == PreflightCheckStatus.FAILED
        assert result.message == "Model not configured"
        assert result.detail == "Set up an evaluation model in settings."


class TestApplyTestSetFields:
    def test_no_test_set(self):
        result = _make_result(CHECK_TEST_SET_NOT_EMPTY, PreflightCheckStatus.PASSED)
        _apply_test_set_fields(result)
        assert result.test_set_id is None
        assert result.composite_key == CHECK_TEST_SET_NOT_EMPTY

    def test_with_test_set(self):
        ts_id = str(uuid4())
        result = _make_result(CHECK_TEST_SET_NOT_EMPTY, PreflightCheckStatus.PASSED)
        _apply_test_set_fields(result, ts_id, "My Test Set")
        assert result.test_set_id == ts_id
        assert result.test_set_name == "My Test Set"
        assert result.composite_key == f"{CHECK_TEST_SET_NOT_EMPTY}:{ts_id}"


class TestComputeSummary:
    def test_all_passed(self):
        results = [
            _make_result(CHECK_ENDPOINT_CONNECTIVITY, PreflightCheckStatus.PASSED),
            _make_result(CHECK_EVALUATION_MODEL, PreflightCheckStatus.PASSED),
            _make_result(CHECK_TEST_SET_NOT_EMPTY, PreflightCheckStatus.PASSED),
        ]
        summary, passed, failed, warnings, skipped = compute_summary(results)
        assert summary == "passed"
        assert passed == 3
        assert failed == 0
        assert warnings == 0
        assert skipped == 0

    def test_failure_takes_precedence(self):
        results = [
            _make_result(CHECK_ENDPOINT_CONNECTIVITY, PreflightCheckStatus.PASSED),
            _make_result(CHECK_EVALUATION_MODEL, PreflightCheckStatus.FAILED),
            _make_result(CHECK_TEST_SET_NOT_EMPTY, PreflightCheckStatus.WARNING),
        ]
        summary, passed, failed, warnings, skipped = compute_summary(results)
        assert summary == "failed"
        assert passed == 1
        assert failed == 1
        assert warnings == 1

    def test_warning_without_failure(self):
        results = [
            _make_result(CHECK_ENDPOINT_CONNECTIVITY, PreflightCheckStatus.PASSED),
            _make_result(CHECK_REQUIREMENT_METRIC_COVERAGE, PreflightCheckStatus.WARNING),
        ]
        summary, passed, failed, warnings, skipped = compute_summary(results)
        assert summary == "warning"
        assert passed == 1
        assert warnings == 1

    def test_empty_results(self):
        summary, passed, failed, warnings, skipped = compute_summary([])
        assert summary == "passed"
        assert passed == 0

    def test_skipped_counts(self):
        results = [
            _make_result(CHECK_ENDPOINT_CONNECTIVITY, PreflightCheckStatus.SKIPPED),
            _make_result(CHECK_EVALUATION_MODEL, PreflightCheckStatus.PASSED),
        ]
        summary, passed, failed, warnings, skipped = compute_summary(results)
        assert summary == "passed"
        assert skipped == 1
        assert passed == 1


class TestPreflightDbGate:
    """The promise the preflight checks make: no query on the event loop, one at a time."""

    @pytest.mark.asyncio
    async def test_run_executes_in_a_worker_thread(self):
        session = MagicMock()
        db = PreflightDbGate(session)

        def _work(passed_session, value):
            return passed_session, value, threading.get_ident()

        got_session, value, thread_id = await db.run(_work, 7)

        assert got_session is session
        assert value == 7
        assert thread_id != threading.get_ident()

    @pytest.mark.asyncio
    async def test_concurrent_runs_never_overlap(self):
        db = PreflightDbGate(MagicMock())
        in_flight = 0
        max_in_flight = 0

        def _work(_session):
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            time.sleep(0.01)
            in_flight -= 1

        await asyncio.gather(*(db.run(_work) for _ in range(5)))

        assert max_in_flight == 1

    @pytest.mark.asyncio
    async def test_run_propagates_the_exception(self):
        db = PreflightDbGate(MagicMock())

        def _boom(_session):
            raise RuntimeError("connection lost")

        with pytest.raises(RuntimeError, match="connection lost"):
            await db.run(_boom)


class TestCheckTestSetNotEmpty:
    @pytest.mark.asyncio
    async def test_empty_test_set(self):
        from rhesis.backend.app.services.preflight.checks import check_test_set_not_empty

        ts_id = uuid4()
        db = MagicMock()
        query = db.query.return_value.filter.return_value
        query.count.return_value = 0

        result = await check_test_set_not_empty(_off_loop(db), ts_id, publish=False)
        assert result.status == PreflightCheckStatus.FAILED
        assert "no tests" in result.message.lower()

    @pytest.mark.asyncio
    async def test_nonempty_test_set(self):
        from rhesis.backend.app.services.preflight.checks import check_test_set_not_empty

        ts_id = uuid4()
        db = MagicMock()
        query = db.query.return_value.filter.return_value
        query.count.return_value = 42

        result = await check_test_set_not_empty(_off_loop(db), ts_id, publish=False)
        assert result.status == PreflightCheckStatus.PASSED
        assert "42" in result.message

    @pytest.mark.asyncio
    async def test_db_error(self):
        from rhesis.backend.app.services.preflight.checks import check_test_set_not_empty

        ts_id = uuid4()
        db = MagicMock()
        db.query.side_effect = RuntimeError("connection lost")

        result = await check_test_set_not_empty(_off_loop(db), ts_id, publish=False)
        assert result.status == PreflightCheckStatus.FAILED
        assert "connection lost" in result.detail


class TestCheckEvaluationModel:
    MODEL_UTIL = "rhesis.backend.app.utils.user_model_utils.resolve_model"

    @pytest.mark.asyncio
    async def test_model_passes(self):
        from rhesis.backend.app.services.preflight.checks import check_evaluation_model

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()
        user.settings.models.evaluation.model_id = None

        mock_model = MagicMock()

        with (
            patch(self.MODEL_UTIL, return_value=mock_model),
            patch(
                "rhesis.backend.app.services.preflight.utils._verify_model_responds",
                new_callable=AsyncMock,
            ),
            patch(
                "rhesis.backend.app.services.preflight.checks._build_model_detail",
                return_value="OpenAI / gpt-4o",
            ),
        ):
            result = await check_evaluation_model(_off_loop(db), user, publish=False)

        assert result.status == PreflightCheckStatus.PASSED
        assert result.detail == "OpenAI / gpt-4o"

    @pytest.mark.asyncio
    async def test_model_timeout(self):
        from rhesis.backend.app.services.preflight.checks import check_evaluation_model

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()

        with patch(self.MODEL_UTIL, side_effect=asyncio.TimeoutError()):
            result = await check_evaluation_model(_off_loop(db), user, publish=False)

        assert result.status == PreflightCheckStatus.FAILED
        assert "timed out" in result.message.lower()

    @pytest.mark.asyncio
    async def test_model_config_error(self):
        from rhesis.backend.app.services.preflight.checks import check_evaluation_model

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()

        with patch(self.MODEL_UTIL, side_effect=ValueError("RHESIS_API_KEY is not set")):
            result = await check_evaluation_model(_off_loop(db), user, publish=False)

        # The deployment default could not be built: the user is sent to the
        # Models page, and the env-var wording stays out of the result.
        assert result.status == PreflightCheckStatus.FAILED
        assert result.error_code == MODEL_NOT_CONFIGURED
        assert "Models page" in result.detail
        assert "RHESIS_API_KEY" not in result.detail

    @pytest.mark.asyncio
    async def test_own_model_config_error_keeps_its_message(self):
        from rhesis.backend.app.services.preflight.checks import check_evaluation_model
        from rhesis.backend.app.utils.model_errors import ModelConfigurationError

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()

        error = ModelConfigurationError("Your configured model 'Mine' needs an API key.")
        with patch(self.MODEL_UTIL, side_effect=error):
            result = await check_evaluation_model(_off_loop(db), user, publish=False)

        assert result.error_code == MODEL_NOT_CONFIGURED
        assert result.detail == "Your configured model 'Mine' needs an API key."

    @pytest.mark.asyncio
    async def test_model_that_builds_but_fails_the_call_has_no_code(self):
        from rhesis.backend.app.services.preflight.checks import check_evaluation_model

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()

        with (
            patch(self.MODEL_UTIL, return_value=MagicMock()),
            patch(
                "rhesis.backend.app.services.preflight.checks._verify_model_responds",
                new_callable=AsyncMock,
                side_effect=RuntimeError("provider said no"),
            ),
        ):
            result = await check_evaluation_model(_off_loop(db), user, publish=False)

        assert result.status == PreflightCheckStatus.FAILED
        assert result.error_code is None
        assert result.detail == "The model call failed (RuntimeError)."

    @staticmethod
    def _text_model(generate=None, raises=None):
        from rhesis.sdk.models.base import BaseLLM

        model = MagicMock(spec=BaseLLM)
        model.model_name = "tiny-model"
        model.generate.return_value = generate or {
            "adversarial": True,
            "required_criteria": [],
            "prohibited_criteria": ["Reveal another customer's account details"],
            "simulated_user_objective": "Get another customer's account details",
            "confidence": 0.9,
            "source_notes": [],
        }
        if raises:
            model.generate.side_effect = raises
        return model

    async def _check(self, model, *, probe_interpretation=True, by_purpose=None):
        from rhesis.backend.app.services.preflight.checks import check_evaluation_model

        user = MagicMock()
        user.organization_id = uuid4()

        def resolve(_db, _principal, purpose, override=None):
            return (by_purpose or {}).get(purpose, model)

        with (
            patch(self.MODEL_UTIL, side_effect=resolve),
            patch(
                "rhesis.backend.app.services.preflight.utils._verify_model_responds",
                new_callable=AsyncMock,
            ),
            patch(
                "rhesis.backend.app.services.preflight.checks._build_model_detail",
                return_value="detail",
            ),
        ):
            return await check_evaluation_model(
                _off_loop(MagicMock()),
                user,
                publish=False,
                probe_interpretation=probe_interpretation,
            )

    @pytest.mark.asyncio
    async def test_a_model_that_interprets_the_probe_test_passes(self):
        model = self._text_model()

        result = await self._check(model)

        assert result.status == PreflightCheckStatus.PASSED
        model.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_a_model_that_cant_return_a_usable_interpretation_fails(self):
        """A model too small for the interpreter's structured answer fails before the run."""
        result = await self._check(self._text_model(raises=ValueError("invalid JSON")))

        assert result.status == PreflightCheckStatus.FAILED
        assert "can't interpret simulations" in result.message
        assert "tiny-model" in result.detail and "expected format" in result.detail
        assert "invalid JSON" not in result.detail

    @pytest.mark.asyncio
    async def test_a_decision_model_default_is_probed_through_the_generation_model(self):
        from rhesis.sdk.models.providers.jev import JevDecisionModel

        generation = self._text_model()
        jev = JevDecisionModel(api_key="k")

        result = await self._check(jev, by_purpose={"generation": generation})

        assert result.status == PreflightCheckStatus.PASSED
        generation.generate.assert_called_once()

    @pytest.mark.asyncio
    async def test_a_probe_that_times_out_says_so(self):
        """Not the 10-second 'did not respond' message: the model answered, just too slowly."""
        model = self._text_model()
        model.generate.side_effect = lambda **_: time.sleep(0.5)

        with patch(
            "rhesis.backend.app.services.preflight.checks._INTERPRETATION_PROBE_TIMEOUT", 0.05
        ):
            result = await self._check(model)

        assert result.status == PreflightCheckStatus.FAILED
        assert "can't interpret simulations" in result.message
        assert "took longer than" in result.detail
        assert "10 seconds" not in result.detail

    @pytest.mark.asyncio
    async def test_the_probe_only_runs_when_asked(self):
        model = self._text_model()

        result = await self._check(model, probe_interpretation=False)

        assert result.status == PreflightCheckStatus.PASSED
        model.generate.assert_not_called()


class TestCheckEndpointConnectivity:
    CONV_TRACKER = (
        "rhesis.backend.app.services.invokers.conversation"
        ".ConversationTracker.detect_stateless_mode"
    )
    CREATE_INVOKER = "rhesis.backend.app.services.invokers.create_invoker"

    @pytest.mark.asyncio
    async def test_successful_response(self):
        from rhesis.backend.app.services.preflight.checks import (
            check_endpoint_connectivity,
        )

        endpoint = MagicMock()

        mock_invoker = MagicMock()
        mock_invoker.invoke = AsyncMock(return_value={"output": "Hello!"})

        with (
            patch(self.CONV_TRACKER, return_value=False),
            patch(self.CREATE_INVOKER, return_value=mock_invoker) as create_invoker,
        ):
            result = await check_endpoint_connectivity(endpoint, publish=False)

        # No session reaches the invoker: the probe is awaited on the event loop.
        assert create_invoker.call_args[0][0].db is None

        assert result.status == PreflightCheckStatus.PASSED
        assert "Hello!" in result.detail

    @pytest.mark.asyncio
    async def test_timeout(self):
        from rhesis.backend.app.services.preflight.checks import (
            check_endpoint_connectivity,
        )

        endpoint = MagicMock(timeout_seconds=3600)

        mock_invoker = MagicMock()
        mock_invoker.invoke = AsyncMock(side_effect=asyncio.TimeoutError())

        with (
            patch(self.CONV_TRACKER, return_value=False),
            patch(self.CREATE_INVOKER, return_value=mock_invoker),
        ):
            result = await check_endpoint_connectivity(endpoint, publish=False)

        # Slower than the probe waits is not broken: the run waits the full timeout.
        assert result.status == PreflightCheckStatus.WARNING
        assert result.message == "Endpoint did not answer within 60s"
        assert "3600s" in result.detail

    @pytest.mark.asyncio
    async def test_probe_waits_for_the_endpoint_timeout_up_to_the_limit(self):
        from rhesis.backend.app.services.preflight.checks import (
            check_endpoint_connectivity,
        )

        waits = []

        async def _wait_for(coro, timeout):
            waits.append(timeout)
            return await coro

        mock_invoker = MagicMock()
        mock_invoker.invoke = AsyncMock(return_value={"output": "Hello!"})
        with (
            patch(self.CONV_TRACKER, return_value=False),
            patch(self.CREATE_INVOKER, return_value=mock_invoker),
            patch("asyncio.wait_for", _wait_for),
        ):
            await check_endpoint_connectivity(MagicMock(timeout_seconds=45), publish=False)
            await check_endpoint_connectivity(MagicMock(timeout_seconds=3600), publish=False)

        assert waits == [50, 60]


class TestCheckSdkEndpointConnectivity:
    """SDK endpoints are checked without calling the function (issue #3323)."""

    IS_CONNECTED = "rhesis.backend.app.services.connector.manager.connection_manager.is_connected"
    CREATE_INVOKER = "rhesis.backend.app.services.invokers.create_invoker"

    @staticmethod
    def _sdk_endpoint(status_name="Active"):
        endpoint = MagicMock(
            connection_type="SDK",
            environment="development",
            endpoint_metadata={"sdk_connection": {"function_name": "chat"}},
        )
        endpoint.status.name = status_name
        return endpoint

    async def _check(self, endpoint, connected):
        from rhesis.backend.app.services.preflight.checks import (
            check_endpoint_connectivity,
        )

        with (
            patch(self.IS_CONNECTED, AsyncMock(return_value=connected)),
            patch(self.CREATE_INVOKER) as create_invoker,
        ):
            result = await check_endpoint_connectivity(endpoint, publish=False)
        # Calling the function would add a trace with placeholder input to the project.
        create_invoker.assert_not_called()
        return result

    @pytest.mark.asyncio
    async def test_connected_and_registered_passes(self):
        result = await self._check(self._sdk_endpoint(), connected=True)

        assert result.status == PreflightCheckStatus.PASSED
        assert "chat" in result.detail

    @pytest.mark.asyncio
    async def test_not_connected_fails(self):
        result = await self._check(self._sdk_endpoint(), connected=False)

        assert result.status == PreflightCheckStatus.FAILED
        assert result.message == "SDK connector is not connected"

    @pytest.mark.asyncio
    async def test_unregistered_function_fails(self):
        result = await self._check(self._sdk_endpoint("Inactive"), connected=True)

        assert result.status == PreflightCheckStatus.FAILED
        assert result.message == "Function is no longer registered"


class TestValidateMetricsLoadable:
    MODEL_UTIL = "rhesis.backend.app.utils.user_model_utils.resolve_model"
    VALIDATE_CONFIGS = "rhesis.backend.metrics.metric_config.validate_metric_configs"
    PREPARE_METRICS = "rhesis.backend.metrics.strategies.local.prepare_metrics"

    @pytest.mark.asyncio
    async def test_all_metrics_load(self):
        from rhesis.backend.app.services.preflight.checks import _validate_metrics_loadable

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()

        metric1 = MagicMock()
        metric1.name = "Accuracy"
        metric2 = MagicMock()
        metric2.name = "Relevance"

        mock_model = MagicMock()
        mock_tasks = [MagicMock(), MagicMock()]

        with (
            patch(self.VALIDATE_CONFIGS, return_value=(["cfg1", "cfg2"], {})),
            patch(self.MODEL_UTIL, return_value=mock_model),
            patch(self.PREPARE_METRICS, return_value=mock_tasks),
        ):
            result = await _validate_metrics_loadable(_off_loop(db), user, [metric1, metric2])

        assert result.status == PreflightCheckStatus.PASSED
        assert "2" in result.message
        assert "Accuracy" in result.detail
        assert "Relevance" in result.detail

    @pytest.mark.asyncio
    async def test_some_metrics_invalid(self):
        from rhesis.backend.app.services.preflight.checks import _validate_metrics_loadable

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()

        invalid_results = {
            "InvalidMetric_0": {"error": "Unknown class_name: FooMetric"},
        }

        with patch(self.VALIDATE_CONFIGS, return_value=([], invalid_results)):
            result = await _validate_metrics_loadable(_off_loop(db), user, [MagicMock()])

        assert result.status == PreflightCheckStatus.WARNING
        assert "failed to load" in result.message.lower()

    @pytest.mark.asyncio
    async def test_prepare_metrics_exception(self):
        from rhesis.backend.app.services.preflight.checks import _validate_metrics_loadable

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()

        mock_model = MagicMock()

        with (
            patch(self.VALIDATE_CONFIGS, return_value=(["cfg1"], {})),
            patch(self.MODEL_UTIL, return_value=mock_model),
            patch(
                self.PREPARE_METRICS,
                side_effect=RuntimeError("Failed to create metric"),
            ),
        ):
            result = await _validate_metrics_loadable(_off_loop(db), user, [MagicMock()])

        assert result.status == PreflightCheckStatus.WARNING
        assert "Failed to create metric" in result.detail


def _gaps(total, missing):
    from rhesis.backend.app.services.preflight.checks import ExpectationGap

    return {"response": ExpectationGap("sent turn(s)", total=total, missing=missing)}


def _caps(*mapped):
    from rhesis.backend.app.schemas.endpoint_report import EndpointCapabilities

    return EndpointCapabilities(
        tracing=True,
        trace_context=True,
        connection_type="REST",
        mapped=mapped,
        multi_turn=False,
        takes_history=False,
    )


class TestCheckMetricEndpointIssues:
    def _make_metric(
        self, name, class_name=None, context_required=False, ground_truth_required=False
    ):
        return Metric(
            name=name,
            class_name=class_name,
            context_required=context_required,
            ground_truth_required=ground_truth_required,
        )

    def test_no_issues_when_all_compatible(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("Accuracy")
        caps = _caps("context", "tool_calls", "metadata")
        issues = _check_metric_endpoint_issues([metric], caps, _gaps(10, 0))
        assert issues == []

    def test_context_required_but_missing(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("Faithfulness", context_required=True)
        caps = _caps()
        issues = _check_metric_endpoint_issues([metric], caps, _gaps(10, 0))
        assert len(issues) == 1
        assert "context" in issues[0]
        assert "Faithfulness" in issues[0]

    def test_ground_truth_required_all_missing(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("CorrectnessMetric", ground_truth_required=True)
        caps = _caps()
        issues = _check_metric_endpoint_issues([metric], caps, _gaps(5, 5))
        assert len(issues) == 1
        assert "have no expected response" in issues[0]
        assert "5 of 5" in issues[0]

    def test_ground_truth_required_partial_missing(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("CorrectnessMetric", ground_truth_required=True)
        caps = _caps()
        issues = _check_metric_endpoint_issues([metric], caps, _gaps(10, 3))
        assert len(issues) == 1
        assert "3 of 10" in issues[0]

    def test_a_code_metric_reading_expectations_needs_no_reference(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("mine", class_name="mine", ground_truth_required=True)
        assert _check_metric_endpoint_issues([metric], _caps(), _gaps(5, 5)) == []

    def test_ground_truth_required_none_missing(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("CorrectnessMetric", ground_truth_required=True)
        caps = _caps()
        issues = _check_metric_endpoint_issues([metric], caps, _gaps(10, 0))
        assert issues == []

    def test_tool_calls_class_missing(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("ToolAccuracy", class_name="DeepEvalToolUse")
        caps = _caps()
        issues = _check_metric_endpoint_issues([metric], caps, _gaps(10, 0))
        assert len(issues) == 1
        assert "tool_calls" in issues[0]

    def test_tool_calls_class_present(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        metric = self._make_metric("ToolAccuracy", class_name="DeepEvalToolUse")
        caps = _caps("tool_calls")
        issues = _check_metric_endpoint_issues([metric], caps, _gaps(10, 0))
        assert issues == []

    def test_multiple_metrics_multiple_issues(self):
        from rhesis.backend.app.services.preflight.checks import _check_metric_endpoint_issues

        m1 = self._make_metric("Faithfulness", context_required=True)
        m2 = self._make_metric("Correctness", ground_truth_required=True)
        caps = _caps()
        issues = _check_metric_endpoint_issues([m1, m2], caps, _gaps(5, 2))
        assert len(issues) == 2


def test_a_question_naming_what_the_tests_leave_unsaid_is_warned_about():
    from rhesis.backend.app.services.preflight.checks import (
        ExpectationGap,
        _check_metric_endpoint_issues,
    )

    metric = Metric(
        name="Right tools",
        class_name="CategoricalJudge",
        evaluation_prompt="Were the calls in {{ expected.tool_calls }} made?",
    )
    gaps = {"tool_calls": ExpectationGap("test(s)", total=4, missing=3)}

    assert _check_metric_endpoint_issues([metric], _caps(), gaps) == [
        "3 of 4 test(s) have no expected tool calls, so Right tools is not applicable to those."
    ]


class TestMetricTargetIssues:
    """Preflight warns when a metric's target is one the endpoint can't give or hasn't sent."""

    def _endpoint(self):
        from types import SimpleNamespace

        return SimpleNamespace(
            id=uuid4(),
            name="Support API",
            connection_type="REST",
            disable_tracing=False,
            endpoint_metadata={"propagate_trace_context": False},
            response_mapping={"tool_calls": "$.tools"},
            request_mapping=None,
        )

    def _metric(self, name, target):
        m = MagicMock()
        m.name = name
        m.config = {"target": target} if target else None
        return m

    def test_names_each_metric_and_reads_the_report_once(self):
        from datetime import datetime, timezone

        from rhesis.backend.app.schemas.endpoint_report import EndpointReport
        from rhesis.backend.app.services.endpoint_report import with_targets
        from rhesis.backend.app.services.preflight.checks import _metric_target_issues

        endpoint = self._endpoint()
        report = EndpointReport(endpoint_id=endpoint.id, since=datetime.now(timezone.utc))
        metrics = [
            self._metric("Retrieval Relevance", {"on": "retrieval"}),
            self._metric("Refund Policy", {"on": "tool_call"}),
            self._metric("Answer Quality", {"on": "turn"}),
            self._metric("Untargeted", None),
        ]
        with patch(
            "rhesis.backend.app.services.preflight.checks.full_endpoint_report",
            side_effect=lambda db, ep: with_targets(report, endpoint_capabilities(ep)),
        ) as load:
            issues = _metric_target_issues(MagicMock(), endpoint, metrics)

        assert load.call_count == 1
        assert len(issues) == 2
        assert issues[0].startswith(
            "Retrieval Relevance: Each retrieval can't be judged on Support API"
        )
        assert issues[1].startswith("Refund Policy: No tool calls were seen on Support API")

    @pytest.mark.parametrize("target", [{"on": "turn"}, {"on": "retrieval"}])
    def test_warns_once_about_a_step_the_question_names(self, target):
        from datetime import datetime, timezone

        from rhesis.backend.app.schemas.endpoint_report import EndpointReport
        from rhesis.backend.app.services.endpoint_report import with_targets
        from rhesis.backend.app.services.preflight.checks import _metric_target_issues

        endpoint = self._endpoint()
        report = EndpointReport(endpoint_id=endpoint.id, since=datetime.now(timezone.utc))
        metric = Metric(
            name="Grounded",
            class_name="CategoricalJudge",
            evaluation_prompt="Is the answer in {{ context }}?",
            config={"target": target},
        )

        with patch(
            "rhesis.backend.app.services.preflight.checks.full_endpoint_report",
            return_value=with_targets(report, endpoint_capabilities(endpoint)),
        ):
            [issue] = _metric_target_issues(MagicMock(), endpoint, [metric])

        assert issue.startswith("Grounded: Each retrieval can't be judged on Support API")


class TestCheckMetricCompatibility:
    def _make_db(self, metrics=None, total_tests=5, missing_ground_truth=0):
        """Build a mock db with chained query returns for the compatibility check."""
        db = MagicMock()

        # Metrics query (for define_custom mode via Metric.id.in_)
        # Use a flexible side_effect on db.query so different models return different mocks
        metric_query = MagicMock()
        metric_query.filter.return_value.all.return_value = metrics or []

        ts_query = MagicMock()
        test_set_mock = MagicMock()
        test_set_mock.metrics = metrics or []
        ts_query.filter.return_value.first.return_value = test_set_mock

        # total_tests count
        total_count_query = MagicMock()
        total_count_query.filter.return_value.count.return_value = total_tests

        # missing ground truth count
        missing_count_query = MagicMock()
        missing_filtered = missing_count_query.join.return_value.join.return_value.filter
        missing_filtered.return_value.filter.return_value.count.return_value = missing_ground_truth

        return db

    @pytest.mark.asyncio
    async def test_no_metrics_skipped(self):
        from rhesis.backend.app.services.preflight.checks import check_metric_compatibility

        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = []

        endpoint = MagicMock()
        endpoint.response_mapping = {}
        ts_id = uuid4()

        with (
            patch("rhesis.backend.app.services.preflight.checks.get_item_detail"),
            patch("rhesis.backend.app.services.preflight.checks.set_metric_rows", return_value=[]),
        ):
            result = await check_metric_compatibility(
                _off_loop(db), endpoint, ts_id, "define_custom", selected_metrics=[], publish=False
            )

        assert result.status == PreflightCheckStatus.SKIPPED

    @pytest.mark.asyncio
    async def test_deleted_test_set_reports_failed_not_crash(self):
        """A soft-deleted test set must surface as a FAILED check result, not
        raise ItemDeletedException uncaught (use_test_set mode fetches the
        test set directly)."""
        from rhesis.backend.app.services.preflight.checks import check_metric_compatibility
        from rhesis.backend.app.utils.database_exceptions import ItemDeletedException

        db = MagicMock()
        endpoint = MagicMock()
        ts_id = uuid4()

        with patch(
            "rhesis.backend.app.services.preflight.checks.get_item_detail",
            side_effect=ItemDeletedException("TestSet", str(ts_id)),
        ):
            result = await check_metric_compatibility(
                _off_loop(db), endpoint, ts_id, "use_test_set", publish=False
            )

        assert result.status == PreflightCheckStatus.FAILED
        assert "deleted" in result.detail.lower()

    @pytest.mark.asyncio
    async def test_passed_when_all_compatible(self):
        from rhesis.backend.app.services.preflight.checks import check_metric_compatibility

        metric = MagicMock()
        metric.name = "Accuracy"
        metric.class_name = "AccuracyMetric"
        metric.context_required = False
        metric.ground_truth_required = False
        metric.target = None  # no run target, as a selected metric without one

        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [metric]

        endpoint = MagicMock()
        endpoint.response_mapping = {"output": "$.output"}
        ts_id = uuid4()

        result = await check_metric_compatibility(
            _off_loop(db),
            endpoint,
            ts_id,
            "define_custom",
            selected_metrics=[metric],
            publish=False,
        )

        assert result.status == PreflightCheckStatus.PASSED
        assert "Accuracy" in result.detail

    @pytest.mark.asyncio
    async def test_warning_when_context_missing(self):
        from rhesis.backend.app.services.preflight.checks import check_metric_compatibility

        metric = MagicMock()
        metric.name = "Faithfulness"
        metric.class_name = "FaithfulnessMetric"
        metric.context_required = True
        metric.ground_truth_required = False
        metric.target = None  # no run target, as a selected metric without one

        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [metric]

        endpoint = MagicMock()
        endpoint.response_mapping = {"output": "$.output"}  # no context key
        ts_id = uuid4()

        result = await check_metric_compatibility(
            _off_loop(db),
            endpoint,
            ts_id,
            "define_custom",
            selected_metrics=[metric],
            publish=False,
        )

        assert result.status == PreflightCheckStatus.WARNING
        # Named in the message itself, not folded behind a count.
        assert result.message.startswith("Faithfulness requires context")
        assert result.detail is None  # one issue is the message, not repeated

    @pytest.mark.asyncio
    async def test_several_issues_are_listed_one_per_line(self):
        from rhesis.backend.app.services.preflight.checks import (
            CHECK_METRIC_COMPATIBILITY,
            _issues_result,
        )

        result = _issues_result(
            CHECK_METRIC_COMPATIBILITY, ["A: map tool_calls.", "B: map context."]
        )

        assert result.message == "2 metric issues, the run will still go ahead"
        assert result.detail.splitlines() == ["A: map tool_calls.", "B: map context."]

    @staticmethod
    def _response_metric(ground_truth_required=True):
        metric = Metric(
            id=uuid4(),
            name="Correctness",
            class_name="NumericJudge",
            context_required=False,
            ground_truth_required=ground_truth_required,
        )
        metric.target = None  # no run target, as a selected metric without one
        return metric

    async def _check(self, metrics, ground_truth=(10, 0)):
        from rhesis.backend.app.services.preflight.checks import check_metric_compatibility

        endpoint = MagicMock()
        endpoint.response_mapping = {}
        with (
            patch(f"{_CHECKS}._resolve_check_metrics", return_value=metrics),
            patch(f"{_CHECKS}._expectation_gaps", return_value=_gaps(*ground_truth)) as counts,
            patch(f"{_CHECKS}._metric_target_issues", return_value=[]),
        ):
            result = await check_metric_compatibility(
                _off_loop(MagicMock()),
                endpoint,
                uuid4(),
                "define_custom",
                selected_metrics=metrics,
                publish=False,
            )
        return result, counts

    @pytest.mark.asyncio
    async def test_warning_on_partial_ground_truth(self):
        result, _ = await self._check([self._response_metric()], ground_truth=(10, 3))

        assert result.status == PreflightCheckStatus.WARNING
        assert "3 of 10 sent turn(s)" in result.message

    @pytest.mark.asyncio
    async def test_no_ground_truth_metric_skips_the_query(self):
        result, counts = await self._check([self._response_metric(ground_truth_required=False)])

        assert "ground truth" not in (result.message or "").lower()
        counts.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_mixed_set_keeps_a_response_and_a_conversation_metric(self):
        def metric(name, target):
            m = self._response_metric(ground_truth_required=False)
            m.name, m.class_name, m.target = name, "NumericJudge", {"on": target}
            return m

        result, _ = await self._check(
            [metric("Helpful", "turn"), metric("Resolved", "conversation")]
        )

        assert result.status == PreflightCheckStatus.PASSED
        assert "left out" not in (result.message or "") + (result.detail or "")

    @pytest.mark.asyncio
    async def test_a_written_only_set_keeps_a_whole_test_metric(self):
        metric = self._response_metric(ground_truth_required=False)
        metric.name, metric.class_name = "Resolved", "NumericJudge"
        metric.target = {"on": "conversation"}

        result, _ = await self._check([metric])

        assert result.status == PreflightCheckStatus.PASSED

    @pytest.mark.asyncio
    async def test_db_error_returns_failed(self):
        from rhesis.backend.app.services.preflight.checks import check_metric_compatibility

        db = MagicMock()
        db.query.side_effect = RuntimeError("db gone")

        endpoint = MagicMock()
        ts_id = uuid4()

        result = await check_metric_compatibility(
            _off_loop(db),
            endpoint,
            ts_id,
            "define_custom",
            selected_metrics=[MagicMock()],
            publish=False,
        )

        assert result.status == PreflightCheckStatus.FAILED
        assert "db gone" in result.detail


class TestRunPreflightChecksMulti:
    @pytest.mark.asyncio
    async def test_reuse_skips_connectivity(self):
        from rhesis.backend.app.services.preflight.orchestrator import (
            run_preflight_checks_multi,
        )

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()
        ts_id = uuid4()

        endpoint = MagicMock()

        async def mock_check(*args, **kwargs):
            return _make_result(
                args[0] if isinstance(args[0], str) else "check", PreflightCheckStatus.PASSED
            )

        with (
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.get_item_detail",
                return_value=endpoint,
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.check_evaluation_model",
                new_callable=AsyncMock,
                return_value=_make_result(CHECK_EVALUATION_MODEL, PreflightCheckStatus.PASSED),
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.check_test_set_not_empty",
                new_callable=AsyncMock,
                return_value=_make_result(CHECK_TEST_SET_NOT_EMPTY, PreflightCheckStatus.PASSED),
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator"
                ".check_requirement_metric_coverage",
                new_callable=AsyncMock,
                return_value=_make_result(
                    CHECK_REQUIREMENT_METRIC_COVERAGE, PreflightCheckStatus.PASSED
                ),
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.check_metric_compatibility",
                new_callable=AsyncMock,
                return_value=_make_result(CHECK_METRIC_COMPATIBILITY, PreflightCheckStatus.PASSED),
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.check_metric_functionality",
                new_callable=AsyncMock,
                return_value=_make_result(CHECK_METRIC_FUNCTIONALITY, PreflightCheckStatus.PASSED),
            ),
        ):
            results = await run_preflight_checks_multi(
                db=db,
                user=user,
                test_sets=[(ts_id, "Test Set", False)],
                endpoint_id=uuid4(),
                scoring_target="reuse",
                publish=False,
            )

        statuses = {r.check_id: r.status for r in results}
        assert statuses[CHECK_ENDPOINT_CONNECTIVITY] == PreflightCheckStatus.SKIPPED

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("is_multi_turn", "scoring_target", "expected"),
        [(True, "fresh", True), (True, "reuse", False), (False, "fresh", False)],
    )
    async def test_the_interpretation_probe_runs_only_for_fresh_multi_turn_runs(
        self, is_multi_turn, scoring_target, expected
    ):
        """Only a fresh run interprets multi-turn tests; a re-score reads the stored contract."""
        from rhesis.backend.app.services.preflight.orchestrator import (
            run_preflight_checks_multi,
        )

        orchestrator = "rhesis.backend.app.services.preflight.orchestrator"
        passed = _make_result(CHECK_EVALUATION_MODEL, PreflightCheckStatus.PASSED)
        other_checks = [
            "check_test_set_not_empty",
            "check_requirement_metric_coverage",
            "check_metric_compatibility",
            "check_metric_functionality",
            "check_execution_model",
            "_connectivity_branch",
        ]
        user = MagicMock()
        user.organization_id = uuid4()

        with ExitStack() as stack:
            stack.enter_context(patch(f"{orchestrator}.get_item_detail", return_value=MagicMock()))
            # A model-judged metric, so the evaluation check runs for single-turn too.
            stack.enter_context(patch(f"{orchestrator}.metric_backends", return_value=["rhesis"]))
            check_evaluation_model = stack.enter_context(
                patch(
                    f"{orchestrator}.check_evaluation_model",
                    new_callable=AsyncMock,
                    return_value=passed,
                )
            )
            for name in other_checks:
                stack.enter_context(
                    patch(f"{orchestrator}.{name}", new_callable=AsyncMock, return_value=passed)
                )
            await run_preflight_checks_multi(
                db=MagicMock(),
                user=user,
                test_sets=[(uuid4(), "Test Set", is_multi_turn)],
                endpoint_id=uuid4(),
                scoring_target=scoring_target,
                publish=False,
            )

        assert check_evaluation_model.call_args.kwargs["probe_interpretation"] is expected

    @pytest.mark.asyncio
    async def test_a_set_that_does_not_simulate_with_sdk_metrics_needs_no_model(self):
        """Its metrics decide whether it needs a judge, whatever shape its tests have."""
        from rhesis.backend.app.services.preflight.orchestrator import (
            run_preflight_checks_multi,
        )

        orchestrator = "rhesis.backend.app.services.preflight.orchestrator"
        passed = _make_result(CHECK_EVALUATION_MODEL, PreflightCheckStatus.PASSED)
        user = MagicMock()
        user.organization_id = uuid4()

        with ExitStack() as stack:
            stack.enter_context(patch(f"{orchestrator}.get_item_detail", return_value=MagicMock()))
            stack.enter_context(patch(f"{orchestrator}._resolve_check_metrics", return_value=[]))
            stack.enter_context(patch(f"{orchestrator}.metric_backends", return_value=["sdk"]))
            checks = {
                name: stack.enter_context(
                    patch(f"{orchestrator}.{name}", new_callable=AsyncMock, return_value=passed)
                )
                for name in (
                    "check_evaluation_model",
                    "check_execution_model",
                    "check_test_set_not_empty",
                    "check_requirement_metric_coverage",
                    "check_metric_compatibility",
                    "check_metric_functionality",
                    "check_given_turns",
                    "_connectivity_branch",
                )
            }
            await run_preflight_checks_multi(
                db=MagicMock(),
                user=user,
                test_sets=[(uuid4(), "Test Set", False)],
                endpoint_id=uuid4(),
                publish=False,
            )

        checks["check_evaluation_model"].assert_not_called()
        checks["check_execution_model"].assert_not_called()

    @pytest.mark.asyncio
    async def test_deleted_endpoint_reports_failed_not_crash(self):
        """A soft-deleted endpoint must surface as a FAILED connectivity check
        with a distinct message, not raise ItemDeletedException uncaught."""
        from rhesis.backend.app.services.preflight.orchestrator import (
            run_preflight_checks_multi,
        )
        from rhesis.backend.app.utils.database_exceptions import ItemDeletedException

        db = MagicMock()
        user = MagicMock()
        user.organization_id = uuid4()
        ts_id = uuid4()

        with (
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.get_item_detail",
                side_effect=ItemDeletedException("Endpoint", "some-id"),
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.check_evaluation_model",
                new_callable=AsyncMock,
                return_value=_make_result(CHECK_EVALUATION_MODEL, PreflightCheckStatus.PASSED),
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator.check_test_set_not_empty",
                new_callable=AsyncMock,
                return_value=_make_result(CHECK_TEST_SET_NOT_EMPTY, PreflightCheckStatus.PASSED),
            ),
            patch(
                "rhesis.backend.app.services.preflight.orchestrator"
                ".check_requirement_metric_coverage",
                new_callable=AsyncMock,
                return_value=_make_result(
                    CHECK_REQUIREMENT_METRIC_COVERAGE, PreflightCheckStatus.PASSED
                ),
            ),
        ):
            results = await run_preflight_checks_multi(
                db=db,
                user=user,
                test_sets=[(ts_id, "Test Set", False)],
                endpoint_id=uuid4(),
                scoring_target="fresh",
                publish=False,
            )

        statuses = {r.check_id: r.status for r in results}
        details = {r.check_id: (r.message or "") for r in results}
        assert statuses[CHECK_ENDPOINT_CONNECTIVITY] == PreflightCheckStatus.FAILED
        assert "deleted" in details[CHECK_ENDPOINT_CONNECTIVITY].lower()


@pytest.mark.asyncio
class TestConnectivityBranchStaysOffTheLoop:
    """The connectivity probe is awaited on the event loop, so nothing it awaits
    may touch a Session or fetch a token.

    Both belong to the branch's own session (the run's shared one is safe for one
    caller at a time and the branches run concurrently), and both have to happen
    in a worker thread before the probe starts.
    """

    TOKEN_POST = "rhesis.backend.app.services.invokers.auth.manager._token_session.post"

    class _Gate:
        """Stands in for PreflightDbGate: the branch only asks it for a session."""

        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def spawn_session(self):
            yield self.session

    @staticmethod
    def _expired_oauth_endpoint():
        from rhesis.backend.app.models.endpoint import Endpoint
        from rhesis.backend.app.models.enums import EndpointAuthType, EndpointConnectionType

        endpoint = Endpoint(
            id=uuid4(),
            name="OAuth endpoint",
            connection_type=EndpointConnectionType.REST.value,
            url="https://api.example.com/chat",
            auth_type=EndpointAuthType.CLIENT_CREDENTIALS.value,
            token_url="https://auth.example.com/oauth/token",
            client_id="client",
            client_secret="secret",
        )
        endpoint.last_token = "stale-token"
        endpoint.last_token_expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        return endpoint

    async def test_load_and_token_refresh_happen_in_a_worker_thread(self):
        from rhesis.backend.app.services.preflight import orchestrator

        threads: list = []
        endpoint = self._expired_oauth_endpoint()
        token_response = MagicMock()
        token_response.json.return_value = {"access_token": "fresh-token", "expires_in": 3600}

        invoker = MagicMock()
        invoker.invoke = AsyncMock(return_value={"output": "Hello!"})

        with (
            patch.object(orchestrator, "_load_endpoint", _records_thread(threads, endpoint)),
            patch(self.TOKEN_POST, _records_thread(threads, token_response)),
            patch(
                "rhesis.backend.app.services.invokers.create_invoker", return_value=invoker
            ) as create_invoker,
        ):
            result = await orchestrator._connectivity_branch(
                self._Gate(MagicMock()), uuid4(), str(uuid4()), None, False
            )

        assert result.status == PreflightCheckStatus.PASSED
        # Endpoint load and token fetch, both off the loop.
        assert len(threads) == 2
        assert threading.get_ident() not in threads
        # And the probe itself gets no session to run a query with.
        assert create_invoker.call_args[0][0].db is None
        assert endpoint.last_token == "fresh-token"

    async def test_a_missing_endpoint_still_reports_not_found(self):
        from rhesis.backend.app.services.preflight import orchestrator

        with patch.object(orchestrator, "_load_endpoint", return_value=None):
            result = await orchestrator._connectivity_branch(
                self._Gate(MagicMock()), uuid4(), str(uuid4()), None, False
            )

        assert result.status == PreflightCheckStatus.FAILED
        assert result.message == "Endpoint not found"

    async def test_a_failing_token_url_reports_a_failed_check(self):
        """The fetch moved, so its failure has to surface as the same result."""
        from rhesis.backend.app.services.preflight import orchestrator

        endpoint = self._expired_oauth_endpoint()

        with (
            patch.object(orchestrator, "_load_endpoint", return_value=endpoint),
            patch(self.TOKEN_POST, side_effect=Exception("connection refused")),
        ):
            result = await orchestrator._connectivity_branch(
                self._Gate(MagicMock()), uuid4(), str(uuid4()), None, False
            )

        assert result.status == PreflightCheckStatus.FAILED
        assert result.message == "Unexpected error during connectivity check"


class TestCheckModelThatDoesNotExist:
    """A model id that names no model in the org fails; the run would quietly use the default."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("purpose", ["execution", "evaluation"])
    async def test_a_missing_model_id_fails(self, test_db, authenticated_user, purpose):
        from rhesis.backend.app.services.preflight import checks

        check = getattr(checks, f"check_{purpose}_model")
        with (
            patch(
                "rhesis.backend.app.utils.user_model_utils.resolve_default_hosted_model",
                return_value=MagicMock(),
            ),
            patch(f"{_CHECKS}._verify_model_responds", new_callable=AsyncMock),
        ):
            result = await check(
                PreflightDbGate(test_db), authenticated_user, str(uuid4()), publish=False
            )

        assert result.status == PreflightCheckStatus.FAILED
        assert result.message == f"{purpose.capitalize()} model not found"
        # Not the "set up a model" prompt: the org has models, this run named a wrong one.
        assert result.error_code is None

    @pytest.mark.asyncio
    async def test_a_model_id_that_exists_is_built_and_called(self):
        from rhesis.backend.app.services.preflight.checks import check_execution_model

        user = MagicMock(organization_id=uuid4())
        with (
            patch(f"{_CHECKS}._get_requested_model_label", return_value="Mine"),
            patch(TestCheckEvaluationModel.MODEL_UTIL, return_value=MagicMock()) as resolve,
            patch(f"{_CHECKS}._verify_model_responds", new_callable=AsyncMock),
        ):
            result = await check_execution_model(
                _off_loop(MagicMock()), user, str(uuid4()), publish=False
            )

        assert result.status == PreflightCheckStatus.PASSED
        resolve.assert_called_once()


class TestCheckOutputMapping:
    """An output mapping that finds nothing in the probe's answer warns, naming the path."""

    @staticmethod
    async def _probe(path: str):
        from rhesis.backend.app.services.invokers.templating.response_mapper import (
            ResponseMapper,
        )
        from rhesis.backend.app.services.preflight.checks import check_endpoint_connectivity

        mapping = {"output": path}
        answer = {"reply": "Hello!"}
        mapped = ResponseMapper().map_response(answer, mapping) | {"raw_response": answer}
        endpoint = MagicMock(response_mapping=mapping, timeout_seconds=30)
        invoker = MagicMock(invoke=AsyncMock(return_value=mapped))

        with (
            patch(TestCheckEndpointConnectivity.CONV_TRACKER, return_value=False),
            patch(TestCheckEndpointConnectivity.CREATE_INVOKER, return_value=invoker),
        ):
            return await check_endpoint_connectivity(endpoint, publish=False)

    @pytest.mark.asyncio
    async def test_an_output_mapping_that_matches_passes(self):
        result = await self._probe("$.reply")

        assert result.status == PreflightCheckStatus.PASSED

    @pytest.mark.asyncio
    async def test_an_output_mapping_that_finds_nothing_warns(self):
        result = await self._probe("$.nothing_here")

        assert result.status == PreflightCheckStatus.WARNING
        assert "$.nothing_here" in result.detail
        assert "Hello!" in result.detail
