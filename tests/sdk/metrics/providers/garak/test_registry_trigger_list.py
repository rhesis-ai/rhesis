"""base.TriggerListDetector reads notes["triggers"], so it must be flagged as needing them."""

import pytest

from rhesis.sdk.metrics.providers.garak import registry

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "path",
    ["base.TriggerListDetector", "garak.detectors.base.TriggerListDetector"],
)
def test_trigger_list_detector_requires_triggers_note(path: str):
    assert registry.is_context_required(path) is True
    assert registry.CONTEXT_REQUIRED_NOTES["garak.detectors.base.TriggerListDetector"] == "triggers"
