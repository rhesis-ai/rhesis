from unittest.mock import patch, MagicMock

import pytest

from rhesis.backend.metrics.strategies.local import (
    evaluation_deadline,
    effective_judge_timeout,
)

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
