"""Environment names an agent process registers under, shared by the SDK and the backend.

Besides the four fixed names, each checkout of a repository gets its own local environment,
``local-<checkout id>``. Two checkouts of one agent (two worktrees, or two coding agents at once)
then register their functions apart, and a run started from one checkout is never answered by
the other one's process.
"""

import re
import secrets
from enum import Enum
from typing import Optional


class Environment(str, Enum):
    PRODUCTION = "production"
    STAGING = "staging"
    DEVELOPMENT = "development"
    LOCAL = "local"


CHECKOUT_PREFIX = f"{Environment.LOCAL.value}-"
_CHECKOUT_ID = re.compile(r"^[a-z0-9]{6,16}$")
_CHECKOUT_ID_LENGTH = 8


def new_checkout_id() -> str:
    """A random id for a checkout, kept in its `.rhesis/settings.local.json`."""
    return secrets.token_hex(_CHECKOUT_ID_LENGTH // 2)


def is_checkout_id(value: Optional[str]) -> bool:
    return bool(value) and bool(_CHECKOUT_ID.match(value))


def checkout_environment(checkout_id: Optional[str]) -> str:
    """``local-<id>`` for a checkout, plain ``local`` when there is none (older settings)."""
    if is_checkout_id(checkout_id):
        return f"{CHECKOUT_PREFIX}{checkout_id}"
    return Environment.LOCAL.value


def is_checkout_environment(name: Optional[str]) -> bool:
    return (
        bool(name)
        and name.startswith(CHECKOUT_PREFIX)
        and is_checkout_id(name[len(CHECKOUT_PREFIX) :])
    )


def is_local_environment(name: Optional[str]) -> bool:
    """``local`` or one checkout's ``local-<id>``: a developer's machine."""
    return name == Environment.LOCAL.value or is_checkout_environment(name)


def is_valid_environment(name: Optional[str]) -> bool:
    return name in {e.value for e in Environment} or is_checkout_environment(name)
