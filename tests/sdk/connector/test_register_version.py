"""Registration reports the SDK version that is installed, so the platform knows whom to
ask to update."""

from rhesis.sdk import __version__
from rhesis.sdk.connector.schemas import RegisterMessage


def test_registration_reports_the_installed_sdk_version():
    assert RegisterMessage(functions=[]).sdk_version == __version__
