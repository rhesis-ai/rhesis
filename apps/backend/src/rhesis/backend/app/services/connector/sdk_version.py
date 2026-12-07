"""The oldest rhesis-sdk a connector may register with, and the update it is told to make."""

import re
from typing import Optional, Tuple

from rhesis.backend.app.constants import MIN_TURN_STAMP_SDK_VERSION
from rhesis.backend.app.services.connector.handlers.registration import reported_sdk_version

#: Connectors below this are refused at registration: their traces carry no turn stamps.
MIN_CONNECTOR_SDK_VERSION = MIN_TURN_STAMP_SDK_VERSION

_RELEASE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _release(version: Optional[str]) -> Optional[Tuple[int, int, int]]:
    match = _RELEASE.match(version or "")
    if match is None:
        return None
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


_MINIMUM = _release(MIN_CONNECTOR_SDK_VERSION) or (0, 0, 0)


def needs_sdk_update(version: Optional[str]) -> bool:
    """Whether a connector on ``version`` is below the minimum. A version that says nothing
    (None, or a placeholder an older SDK sent) counts as older."""
    release = _release(reported_sdk_version(version) if version else None)
    return release is None or release < _MINIMUM


def sdk_update_reason(version: Optional[str]) -> str:
    """Why a connector was refused, sent as the WebSocket close reason (at most 123 bytes)."""
    running = f"rhesis-sdk {version[:20]}" if version else "This rhesis-sdk"
    return (
        f"{running} is too old. Install rhesis-sdk {MIN_CONNECTOR_SDK_VERSION} or later: "
        "pip install -U rhesis-sdk"
    )
