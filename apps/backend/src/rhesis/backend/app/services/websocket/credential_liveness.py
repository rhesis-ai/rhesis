"""Re-check that the credential behind an open WebSocket is still valid.

A socket authenticates once, at connect, with a browser/JWT session, a
short-lived WS token, or an ``rh-*`` API token. The membership re-check closes a
socket once its user leaves the organization; this adds the matching check for
the *credential*, so a logged-out session or a revoked API token drops its open
socket instead of living on until the client happens to disconnect.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import anyio

from rhesis.backend.app.auth.session_invalidation import is_session_revoked

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SocketCredential:
    """What a socket authenticated with, enough to re-check it on a timer.

    At most one identifying field is set:

    - ``session_issued_at``: a browser/JWT session, or a WS token minted from
      one. Logout and password change write a per-user "revoked before" mark in
      Redis; a session issued earlier than the mark is revoked.
    - ``api_token_value``: an ``rh-*`` API token, revoked when its row is deleted
      or it expires.
    - ``client_token``: the (organization, client, issued-at) of a JWT issued to
      an API client, revoked when the client is rotated, disabled or deleted.
    - ``oauth_grant``: the (grant, user, client, issued-at) of a browser sign-in
      JWT, revoked when its grant is signed out.

    Service delegation JWTs carry none of these and are treated as always-current.
    """

    user_id: str
    session_issued_at: Optional[int] = None
    api_token_value: Optional[str] = None
    client_token: Optional[tuple[str, str, int]] = None
    oauth_grant: Optional[tuple[str, str, str, int]] = None


def credential_from_bearer(token: str, user_id: str, is_session: bool) -> SocketCredential:
    """Describe the credential a Bearer-authenticated socket opened with.

    An ``rh-*`` token is re-checked by its DB row; a session JWT by its issue
    time against the per-user logout mark; a browser sign-in JWT against its grant;
    an API client's (``azp``) JWT against its client.
    """
    if token.startswith("rh-"):
        return SocketCredential(user_id=user_id, api_token_value=token)
    try:
        from rhesis.backend.app.auth.token_utils import verify_jwt_token
        from rhesis.backend.app.auth.user_utils import (
            client_token_claims,
            get_secret_key,
            oauth_grant_claims,
        )

        payload = verify_jwt_token(token, get_secret_key())
        # Browser sign-in tokens carry ``azp`` too, so ``grant`` is checked first.
        if "grant" in payload:
            return SocketCredential(user_id=user_id, oauth_grant=oauth_grant_claims(payload))
        if "azp" in payload:
            return SocketCredential(user_id=user_id, client_token=client_token_claims(payload))
        if is_session:
            return SocketCredential(user_id=user_id, session_issued_at=int(payload["iat"]))
    except Exception:
        logger.debug("Could not read JWT claims for WebSocket credential re-check", exc_info=True)
    return SocketCredential(user_id=user_id)


def _api_token_valid(token_value: str) -> bool:
    """Whether an ``rh-*`` token still exists and has not expired. One DB read."""
    from rhesis.backend.app.auth.token_validation import validate_token
    from rhesis.backend.app.database import get_db

    with get_db() as db:
        is_valid, _ = validate_token(token_value, update_usage=False, db=db)
        return is_valid


async def credential_is_current(credential: SocketCredential) -> bool:
    """True while the credential that opened the socket is still valid.

    A failed lookup counts as current, matching the membership re-check: a Redis
    or database hiccup must not drop every open socket, and the next interval
    re-checks. A positive revocation signal (logout mark, missing token) still
    closes the socket.
    """
    try:
        if credential.session_issued_at is not None:
            return not await is_session_revoked(credential.user_id, credential.session_issued_at)
        if credential.api_token_value is not None:
            return await anyio.to_thread.run_sync(_api_token_valid, credential.api_token_value)
        if credential.client_token is not None:
            from rhesis.backend.app.auth.user_utils import client_token_current

            return await anyio.to_thread.run_sync(client_token_current, *credential.client_token)
        if credential.oauth_grant is not None:
            from rhesis.backend.app.auth.user_utils import oauth_grant_allows

            return await anyio.to_thread.run_sync(oauth_grant_allows, *credential.oauth_grant)
        return True
    except Exception as e:
        logger.warning(
            "WebSocket credential re-check failed for user %s: %s", credential.user_id, e
        )
        return True
