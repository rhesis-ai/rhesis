"""
Tests for per-test metric resolution in batch execution.

Each test's metrics are resolved on their own (``MetricScopes``), so tests of different
requirements, or with metrics of their own, are judged by their own metrics.
"""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.jobs.execution.batch.context import ExecutionContext

# ============================================================================
# Helpers
# ============================================================================


def _prefetched(session, tests, organization_id):
    """Stands in for the bulk test load: every test runnable, none with input files."""
    return (
        {
            str(t.id): {"test": t, "prompt_content": "prompt", "expected_response": "expected"}
            for t in tests
        },
        set(),
    )


def _make_metric_config(
    name: str,
    class_name: str,
) -> MagicMock:
    mc = MagicMock()
    mc.name = name
    mc.class_name = class_name
    return mc


def _make_execution_context(**overrides) -> ExecutionContext:
    """Build a minimal ExecutionContext with sensible defaults."""
    defaults = dict(
        test_run=MagicMock(),
        test_set=MagicMock(),
        endpoint=MagicMock(),
        organization_id="org-1",
        user_id="user-1",
    )
    defaults.update(overrides)
    return ExecutionContext(**defaults)


# ============================================================================
# ExecutionContext.get_metric_configs_for_test
# ============================================================================


class TestGetMetricConfigsForTest:
    """Tests for the per-test metric lookup method on ExecutionContext."""

    def test_returns_per_test_configs(self):
        """Returns per-test configs when available."""
        mc_a = [_make_metric_config("MetricA", "JudgeA")]
        mc_b = [_make_metric_config("MetricB", "JudgeB")]
        ctx = _make_execution_context(
            per_test_metric_configs={"test-1": mc_a, "test-2": mc_b},
        )

        assert ctx.get_metric_configs_for_test("test-1") == mc_a
        assert ctx.get_metric_configs_for_test("test-2") == mc_b

    def test_returns_empty_for_unknown_test(self):
        """Returns empty list for a test ID not in per_test_metric_configs."""
        mc_a = [_make_metric_config("MetricA", "JudgeA")]
        ctx = _make_execution_context(
            per_test_metric_configs={"test-1": mc_a},
        )

        assert ctx.get_metric_configs_for_test("unknown-id") == []


class TestHasMetrics:
    """Tests for the has_metrics property."""

    def test_false_when_empty(self):
        ctx = _make_execution_context()
        assert ctx.has_metrics is False

    def test_true_with_per_test(self):
        ctx = _make_execution_context(
            per_test_metric_configs={"t1": [_make_metric_config("M", "J")]}
        )
        assert ctx.has_metrics is True


# ============================================================================
# prefetch_execution_context: each test's metrics
# ============================================================================


class TestPrefetchMetricResolution:
    """prefetch_execution_context builds each test's configs from its own scopes."""

    @staticmethod
    def _test(test_id):
        test = MagicMock(id=test_id, project_id=None, requirement_id=uuid4())
        test.test_metadata = None
        return test

    def test_each_test_gets_its_own_configs(self):
        test_1, test_2 = self._test("t1"), self._test("t2")
        configs = {"t1": [_make_metric_config("A", "JudgeA")], "t2": []}
        scopes = MagicMock()
        scopes.configs.side_effect = lambda test: configs[test.id]

        test_run = MagicMock(run_config={}, project_id=None, organization_id=uuid4())
        endpoint = MagicMock(project_id=None, environment=None)

        with (
            patch("rhesis.backend.app.database.bind_scope_to_session"),
            patch("rhesis.backend.app.services.test_set.get_test_set", return_value=MagicMock()),
            patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint),
            patch("rhesis.backend.app.services.invokers.auth.manager.AuthenticationManager"),
            patch("rhesis.backend.app.config.settings.get_model_settings"),
            patch(
                "rhesis.backend.jobs.execution.batch.context._prefetch_tests",
                side_effect=_prefetched,
            ),
            patch("rhesis.backend.app.services.metric_scope.MetricScopes", return_value=scopes),
        ):
            from rhesis.backend.jobs.execution.batch.context import prefetch_execution_context

            ctx = prefetch_execution_context(MagicMock(), test_run, [test_1, test_2])

        assert ctx.per_test_metric_configs == configs
        assert ctx.get_metric_configs_for_test("t1")[0].class_name == "JudgeA"
        assert ctx.get_metric_configs_for_test("t2") == []


# ============================================================================
# Batch evaluation uses per-test configs
# ============================================================================


class TestBatchEvaluationPerTestMetrics:
    """Tests that batch evaluation passes the correct per-test metrics."""

    @pytest.mark.asyncio
    async def test_evaluate_uses_per_test_configs(self):
        """evaluate_metrics passes the test's own configs to the evaluator."""
        mc_a = _make_metric_config("MetricA", "JudgeA")
        mc_b = _make_metric_config("MetricB", "JudgeB")

        ctx = _make_execution_context(
            per_test_metric_configs={
                "test-1": [mc_a],
                "test-2": [mc_b],
            },
        )

        mock_evaluator = MagicMock()
        mock_evaluator.a_evaluate = MagicMock(return_value={"MetricA": {"is_successful": True}})
        # Make it awaitable
        import asyncio

        future = asyncio.Future()
        future.set_result({"MetricA": {"is_successful": True}})
        mock_evaluator.a_evaluate.return_value = future

        test = MagicMock(
            turns=[{"input": "prompt", "expect": {"response": "expected"}}],
            expect_data={},
            goal=None,
            restrictions=None,
            test_metadata=None,
        )

        with (
            patch(
                "rhesis.backend.app.utils.response_extractor.extract_response_with_fallback",
                return_value="response text",
            ),
            patch(
                "rhesis.backend.app.utils.response_extractor.normalize_context_to_list",
                return_value=[],
            ),
        ):
            from rhesis.backend.jobs.execution.batch.evaluation import (
                evaluate_metrics,
            )

            await evaluate_metrics(
                ctx=ctx,
                evaluator=mock_evaluator,
                test=test,
                test_id="test-1",
                output={"output": "response text"},
                prompt_content="prompt",
                expected_response="expected",
                conversational=False,
            )

        # The evaluator should have been called with test-1's metric (MetricA),
        # not test-2's (MetricB).
        metrics_passed = mock_evaluator.a_evaluate.call_args.args[0]
        assert len(metrics_passed) == 1
        assert metrics_passed[0].class_name == "JudgeA"
