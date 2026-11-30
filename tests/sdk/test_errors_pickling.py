"""Exceptions that take more than a message survive pickling, as Celery needs."""

import pickle

import pytest

from rhesis.sdk.agents.mcp.exceptions import (
    MCPApplicationError,
    MCPConfigurationError,
    MCPError,
)
from rhesis.sdk.errors import RebuiltFromInitArgs
from rhesis.sdk.models.providers.native import PlatformRefusedCall, PlatformThrottledCall


class _TwoArgs(RebuiltFromInitArgs, Exception):
    def __init__(self, code: int, *, label: str = "x"):
        super().__init__(f"{label}-{code}")
        self.code = code
        self.label = label


def test_rebuilds_from_init_args_and_keeps_state():
    exc = _TwoArgs(7, label="y")
    exc.note = "added later"

    copy = pickle.loads(pickle.dumps(exc))

    assert type(copy) is _TwoArgs
    assert (copy.code, copy.label, str(copy), copy.note) == (7, "y", "y-7", "added later")


@pytest.mark.parametrize(
    "exc",
    [
        PlatformRefusedCall("Daily limit reached", "hosted_model_org_daily_limit", 503),
        PlatformThrottledCall("Slow down", 12),
        MCPError("boom", category="connection", status_code=503),
        MCPApplicationError(404, "Not found"),
        MCPConfigurationError("bad config"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_sdk_exceptions_survive_pickling(exc):
    copy = pickle.loads(pickle.dumps(exc))
    assert type(copy) is type(exc)
    assert str(copy) == str(exc)
    assert copy.__dict__ == exc.__dict__
