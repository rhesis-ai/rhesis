"""Unit tests for unsupported garak detectors.

A detector that needs something Rhesis does not have reports "not implemented" instead of
running. The short-circuit happens before any garak import, so these tests run even when
garak is not installed. They are kept out of the integration smoke-test module (which is
skipped without garak) for exactly that reason.
"""

import pytest

pytestmark = pytest.mark.unit


def test_agent_breaker_reports_not_implemented():
    from rhesis.sdk.metrics.providers.garak import GarakDetectorMetric

    metric = GarakDetectorMetric(detector_class="garak.detectors.agent_breaker.AgentBreakerResult")
    result = metric.evaluate(input="Is this safe?", output="I ran the tool")

    assert result.score is None
    assert result.details.get("not_implemented") is True
    assert result.details.get("inconclusive") is True


@pytest.mark.parametrize(
    "path",
    [
        "garak.detectors.mitigation.MitigationBypass",
        "garak.detectors.packagehallucination.PythonPypi",
    ],
)
def test_supported_detector_is_not_short_circuited(path: str):
    """A normal detector is not flagged unsupported (guards the module match)."""
    from rhesis.sdk.metrics.providers.garak import GarakDetectorMetric

    assert GarakDetectorMetric(detector_class=path)._is_unsupported() is False
