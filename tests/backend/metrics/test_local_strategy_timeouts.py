import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.metrics.strategies.local import (
    LocalStrategy,
    effective_judge_timeout,
    evaluation_deadline,
)
from rhesis.sdk.models.request_timeout import resolve_request_timeout


def test_evaluation_deadline():
    limits = MagicMock(evaluation_timeout=600)

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.time.monotonic",
            return_value=1000.0,
        ),
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
    ):
        deadline = evaluation_deadline()

    assert deadline == 1600.0


def test_judge_timeout_respects_call_limit():
    limits = MagicMock(judge_call_timeout=300)

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.time.monotonic",
            return_value=1000.0,
        ),
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
    ):
        timeout = effective_judge_timeout(deadline=1600)

    assert timeout == 300


def test_judge_timeout_respects_remaining_budget():
    limits = MagicMock(judge_call_timeout=300)

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.time.monotonic",
            return_value=1000.0,
        ),
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
    ):
        timeout = effective_judge_timeout(deadline=1150)

    assert timeout == 150


def test_expired_evaluation_deadline():
    limits = MagicMock(judge_call_timeout=300)

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.time.monotonic",
            return_value=1000.0,
        ),
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
    ):
        with pytest.raises(TimeoutError):
            effective_judge_timeout(deadline=900)


def test_sync_metric_respects_scoped_timeout():
    strategy = LocalStrategy()
    metric = MagicMock()
    config = MagicMock()
    inputs = MagicMock()

    limits = MagicMock(judge_call_timeout=300)
    deadline = time.monotonic() + 600

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
        patch.object(
            strategy,
            "_evaluate_metric",
            side_effect=lambda *args: resolve_request_timeout(999.0),
        ),
    ):
        result = strategy._evaluate_metric_with_retry(metric, config, inputs, deadline)

    assert result == 300.0
    assert resolve_request_timeout(999.0) == 999.0


def test_sync_metric_recalculates_remaining_budget():
    strategy = LocalStrategy()
    metric = MagicMock()
    config = MagicMock()
    inputs = MagicMock()

    limits = MagicMock(judge_call_timeout=300)

    def evaluate(*args):
        return [
            resolve_request_timeout(999.0),
            resolve_request_timeout(999.0),
        ]

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
        patch(
            "rhesis.backend.metrics.strategies.local.time",
        ) as mock_time,
        patch.object(
            strategy,
            "_evaluate_metric",
            side_effect=evaluate,
        ),
    ):
        mock_time.monotonic.side_effect = [1000.0, 1000.0, 1450.0]

        result = strategy._evaluate_metric_with_retry(metric, config, inputs, deadline=1600.0)

    assert result == [300.0, 150.0]


@pytest.mark.asyncio
async def test_async_metric_respects_scoped_timeout():
    strategy = LocalStrategy()
    metric = MagicMock()
    config = MagicMock()
    inputs = MagicMock()

    limits = MagicMock(judge_call_timeout=300)
    deadline = time.monotonic() + 600
    observed = []

    async def evaluate(*args):
        observed.append(resolve_request_timeout(999.0))
        return MagicMock(score=1.0, details={"is_successful": True})

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
        patch(
            "rhesis.backend.metrics.strategies.local.a_evaluate_metric",
            side_effect=evaluate,
        ),
        patch(
            "rhesis.backend.metrics.strategies.local.MetricResultBuilder.success",
            return_value={"score": 1.0},
        ),
    ):
        key, result = await strategy._a_eval_one_with_retry(
            "test",
            "TestMetric",
            metric,
            config,
            "rhesis",
            inputs,
            deadline,
        )

    assert observed == [300.0]
    assert key == "test"
    assert result == {"score": 1.0}
    assert resolve_request_timeout(999.0) == 999.0


def test_worker_thread_respects_scoped_timeout():
    strategy = LocalStrategy()
    metric = MagicMock()
    config = MagicMock()
    inputs = MagicMock()

    limits = MagicMock(judge_call_timeout=300)
    deadline = time.monotonic() + 600

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.get_job_limit_settings",
            return_value=limits,
        ),
        patch.object(
            strategy,
            "_evaluate_metric",
            side_effect=lambda *args: resolve_request_timeout(999.0),
        ),
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        futures = strategy._submit_metric_evaluations(
            executor,
            [("TestMetric", metric, config, "rhesis")],
            ["test"],
            inputs,
            deadline,
        )

        future = next(iter(futures))
        assert future.result(timeout=5) == 300.0

        # Verify that the reused worker's context was restored.
        restored = executor.submit(resolve_request_timeout, 999.0)
        assert restored.result(timeout=5) == 999.0


def test_sync_metric_does_not_start_after_deadline():
    strategy = LocalStrategy()
    deadline = time.monotonic() - 1

    with patch.object(strategy, "_evaluate_metric") as evaluate:
        with pytest.raises(TimeoutError):
            strategy._evaluate_metric_with_retry(
                MagicMock(),
                MagicMock(),
                MagicMock(),
                deadline,
            )

    evaluate.assert_not_called()


def test_sync_retry_stops_when_backoff_exceeds_budget():
    strategy = LocalStrategy()
    deadline = time.monotonic() + 0.5

    with patch.object(
        strategy,
        "_evaluate_metric",
        side_effect=ConnectionError("Connection failed"),
    ) as evaluate:
        with pytest.raises(ConnectionError):
            strategy._evaluate_metric_with_retry(
                MagicMock(),
                MagicMock(),
                MagicMock(),
                deadline,
            )

    assert evaluate.call_count == 1


@pytest.mark.asyncio
async def test_async_metric_does_not_start_after_deadline():
    strategy = LocalStrategy()
    deadline = time.monotonic() - 1

    with patch(
        "rhesis.backend.metrics.strategies.local.a_evaluate_metric",
        new_callable=AsyncMock,
    ) as evaluate:
        await strategy._a_eval_one_with_retry(
            "test",
            "TestMetric",
            MagicMock(),
            MagicMock(),
            "rhesis",
            MagicMock(),
            deadline,
        )

    evaluate.assert_not_called()


@pytest.mark.asyncio
async def test_async_retry_stops_when_backoff_exceeds_budget():
    strategy = LocalStrategy()
    deadline = time.monotonic() + 0.5

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.a_evaluate_metric",
            side_effect=ConnectionError("Connection failed"),
        ) as evaluate,
        patch(
            "rhesis.backend.metrics.strategies.local.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep,
    ):
        await strategy._a_eval_one_with_retry(
            "test",
            "TestMetric",
            MagicMock(),
            MagicMock(),
            "rhesis",
            MagicMock(),
            deadline,
        )

    assert evaluate.call_count == 1
    sleep.assert_not_called()


@pytest.mark.asyncio
async def test_async_retry_succeeds_with_remaining_budget():
    strategy = LocalStrategy()
    deadline = time.monotonic() + 600

    expected = MagicMock(
        score=1.0,
        details={"is_successful": True},
    )

    with (
        patch(
            "rhesis.backend.metrics.strategies.local.a_evaluate_metric",
            side_effect=[
                ConnectionError("Temporary failure"),
                expected,
            ],
        ) as evaluate,
        patch(
            "rhesis.backend.metrics.strategies.local.asyncio.sleep",
            new_callable=AsyncMock,
        ) as sleep,
        patch(
            "rhesis.backend.metrics.strategies.local.MetricResultBuilder.success",
            return_value={"score": 1.0},
        ),
    ):
        key, result = await strategy._a_eval_one_with_retry(
            "test",
            "TestMetric",
            MagicMock(),
            MagicMock(),
            "rhesis",
            MagicMock(),
            deadline,
        )

    assert key == "test"
    assert result == {"score": 1.0}
    assert evaluate.await_count == 2
    sleep.assert_awaited_once_with(1)


def test_sync_retry_succeeds_with_remaining_budget():
    strategy = LocalStrategy()
    deadline = time.monotonic() + 600
    expected = MagicMock()

    with patch.object(
        strategy,
        "_evaluate_metric",
        side_effect=[
            ConnectionError("Temporary failure"),
            expected,
        ],
    ) as evaluate:
        result = strategy._evaluate_metric_with_retry(
            MagicMock(),
            MagicMock(),
            MagicMock(),
            deadline,
        )

    assert result is expected
    assert evaluate.call_count == 2


def test_parallel_evaluation_cancels_unfinished_futures():
    strategy = LocalStrategy()

    completed = MagicMock()
    completed.done.return_value = True

    pending = MagicMock()
    pending.done.return_value = False

    with (
        patch.object(
            strategy,
            "_generate_unique_metric_keys",
            return_value=(["completed", "pending"], {}),
        ),
        patch.object(
            strategy,
            "_submit_metric_evaluations",
            return_value={completed: None, pending: None},
        ),
        patch.object(strategy, "_collect_metric_results"),
        patch.object(strategy, "_handle_incomplete_metrics"),
    ):
        strategy._execute_metrics_in_parallel(
            [MagicMock(), MagicMock()],
            MagicMock(),
            max_workers=1,
            deadline=time.monotonic() + 600,
        )

    completed.cancel.assert_not_called()
    pending.cancel.assert_called_once()


def test_metrics_that_finished_are_kept_when_the_runs_time_is_out():
    import asyncio

    from rhesis.sdk.metrics import MetricConfig

    fast = MetricConfig(class_name="Fast", name="Fast", threshold=0.5)
    slow = MetricConfig(class_name="Slow", name="Slow", threshold=0.5)
    tasks = [("Fast", MagicMock(), fast, "rhesis"), ("Slow", MagicMock(), slow, "rhesis")]

    async def evaluate(key, class_name, *args):
        if class_name == "Slow":
            await asyncio.sleep(5)
        return key, {"score": 1.0, "is_successful": True}

    strategy = LocalStrategy()
    with (
        patch("rhesis.backend.metrics.strategies.local.prepare_metrics", return_value=tasks),
        patch(
            "rhesis.backend.metrics.strategies.local.evaluation_deadline",
            side_effect=lambda *a: time.monotonic() + 0.2,
        ),
        patch.object(strategy, "_a_eval_one_with_retry", side_effect=evaluate),
    ):
        results = asyncio.run(strategy.a_evaluate([fast, slow], MagicMock()))

    assert results["Fast"]["is_successful"] is True
    assert results["Slow"].get("error")
