"""Registration reports the SDK version that is installed, so the platform knows whom to
ask to update."""

import logging
from unittest.mock import patch

import pytest

from rhesis.sdk import __version__
from rhesis.sdk.connector.manager import ConnectorManager, warn_if_outdated
from rhesis.sdk.connector.schemas import CONNECTED_MIN_SDK_VERSION, RegisterMessage


def test_registration_reports_the_installed_sdk_version():
    assert RegisterMessage(functions=[]).sdk_version == __version__


def test_this_release_is_the_first_that_stamps_turns():
    """The platform refuses connectors below 0.24.0, whose traces carry no turn stamps."""
    assert tuple(int(part) for part in __version__.split(".")[:2]) >= (0, 24)


@pytest.mark.parametrize(
    "minimum, running, warned",
    [
        ("0.25.0", "0.24.0", True),
        ("0.24.0", "0.24.0", False),
        ("0.24.0", "0.24.3", False),
        (None, "0.24.0", False),  # an older platform sends no minimum
        ("0.25.0", "0.0.0+dev", True),
        ("garbled", "0.24.0", False),
    ],
)
def test_warns_when_the_platform_needs_a_newer_sdk(caplog, minimum, running, warned):
    with caplog.at_level(logging.WARNING, logger="rhesis.sdk.connector.manager"):
        assert warn_if_outdated(minimum, running) is warned

    assert ("pip install -U" in caplog.text) is warned


@pytest.mark.asyncio
async def test_the_connected_message_carries_the_minimum():
    manager = ConnectorManager(api_key="key", project_id="project")
    with patch("rhesis.sdk.connector.manager.warn_if_outdated") as warn:
        await manager._handle_message(
            {"type": "connected", "connection_id": "c", CONNECTED_MIN_SDK_VERSION: "9.0.0"}
        )

    warn.assert_called_once_with("9.0.0")
