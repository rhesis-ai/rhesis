"""Extension point for checking a client-bound JWT against its client's current state.

A JWT carrying ``azp`` was minted for an EE API client. Whether it is still good
depends on that client's row (its current ``token_epoch``, and whether it is
disabled or deleted), which core does not model. EE registers a check here at
bootstrap; with none registered, core refuses every client-bound JWT.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Callable, Optional

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

#: (session, organization_id, client_id, issued_at) -> whether the token is still good.
ClientTokenCheck = Callable[["Session", str, str, int], bool]

_check: Optional[ClientTokenCheck] = None


def register_client_token_check(check: ClientTokenCheck) -> None:
    """Install *check*. Registering the same callable twice is a no-op; a different one raises."""
    global _check
    if _check is check:
        return
    if _check is not None:
        raise RuntimeError("client token check already registered")
    _check = check
    logger.info("Client token check registered: %s", check.__qualname__)


def get_client_token_check() -> Optional[ClientTokenCheck]:
    return _check


def reset_client_token_check() -> None:
    """Clear the registered check. Used by tests."""
    global _check
    _check = None
