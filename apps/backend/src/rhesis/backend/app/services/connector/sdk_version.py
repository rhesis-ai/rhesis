"""The oldest rhesis-sdk a connector may register with, and the update it is told to make."""

import re
from typing import Any, Optional, Tuple

from rhesis.backend.app.constants import MIN_TURN_STAMP_SDK_VERSION

_RELEASE = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _release(version: Any) -> Optional[Tuple[int, ...]]:
    match = _RELEASE.match(version) if isinstance(version, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def needs_sdk_update(version: Any) -> bool:
    """Whether a connector on ``version`` is below the minimum. A version that says nothing
    counts as older; the placeholders older SDKs sent ("0.4.2", "0.0.0") are below it."""
    release = _release(version)
    return release is None or release < _release(MIN_TURN_STAMP_SDK_VERSION)


def sdk_update_reason(version: Any) -> str:
    """Why a connector was refused, sent as the WebSocket close reason (at most 123 bytes)."""
    shown = re.sub(r"[^0-9A-Za-z.+-]", "", version)[:20] if isinstance(version, str) else ""
    running = f"rhesis-sdk {shown}" if shown else "This rhesis-sdk"
    return (
        f"{running} is too old. Install rhesis-sdk {MIN_TURN_STAMP_SDK_VERSION} or later: "
        "pip install -U rhesis-sdk"
    )
