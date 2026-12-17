"""Give a local instance its Rhesis platform key by signing in to Rhesis cloud.

The local instance is an OAuth client of the cloud (the first-party client
``<cloud>/oauth/clients/local-instance.json``). After the person approves on the
cloud's consent page, the cloud answers the code exchange with an ``rh-`` key
scoped to the model routes, and it is stored where ``platform_key`` already
looks. ``RHESIS_API_KEY`` in ``.env`` keeps working when no link exists.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlencode, urlsplit

import httpx
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.constants import OAUTH_PKCE_METHOD, OAUTH_RESPONSE_TYPE, OAuthScope
from rhesis.backend.app.auth.oauth_clients import (
    CLOUD_LINK_CALLBACK_PATH,
    LOCAL_INSTANCE_CLIENT_PATH,
    LOOPBACK_HOSTS,
)
from rhesis.backend.app.auth.pkce import generate_pkce
from rhesis.backend.app.auth.used_token_store import (
    TokenStoreUnavailableError,
    consume_one_use,
    store_one_use,
)
from rhesis.backend.app.config.settings import get_frontend_settings, get_rhesis_settings
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services import model_setup as model_setup_service
from rhesis.backend.app.services import platform_key as platform_key_service

logger = logging.getLogger(__name__)

_STATE_PREFIX = "cloud_link:"
_STATE_TTL_SECONDS = 600
_HTTP_TIMEOUT_SECONDS = 10.0
LINKED = "linked"
FAILED = "failed"


class CloudLinkError(Exception):
    """Starting the link failed; ``message`` is one of our sentences, safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class CloudEndpoints:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str


async def _cloud_endpoints() -> CloudEndpoints:
    """The cloud's own discovery document. RFC 8414 3.3: its issuer must match."""
    cloud = get_rhesis_settings().base_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as http:
            response = await http.get(f"{cloud}/.well-known/oauth-authorization-server")
        response.raise_for_status()
        document = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise CloudLinkError(f"Could not reach Rhesis cloud at {cloud}.") from exc
    issuer = str(document.get("issuer", "")).rstrip("/")
    if issuer != cloud:
        raise CloudLinkError(f"Rhesis cloud at {cloud} did not identify itself.")
    try:
        return CloudEndpoints(
            issuer=issuer,
            authorization_endpoint=str(document["authorization_endpoint"]),
            token_endpoint=str(document["token_endpoint"]),
        )
    except KeyError as exc:
        raise CloudLinkError(f"Rhesis cloud at {cloud} does not offer sign-in.") from exc


def callback_url(local_issuer: Optional[str]) -> str:
    """Where the cloud sends the browser back. The cloud only allows loopback here."""
    if not local_issuer or urlsplit(local_issuer).hostname not in LOOPBACK_HOSTS:
        raise CloudLinkError(
            "Signing in to Rhesis cloud works only for a Rhesis instance on this computer."
        )
    return f"{local_issuer}{CLOUD_LINK_CALLBACK_PATH}"


async def start(user: User, local_issuer: Optional[str]) -> str:
    """Return the cloud consent URL and remember the attempt for its callback."""
    redirect_uri = callback_url(local_issuer)
    endpoints = await _cloud_endpoints()
    verifier, challenge = generate_pkce()
    state = secrets.token_urlsafe(32)
    client_id = f"{endpoints.issuer}{LOCAL_INSTANCE_CLIENT_PATH}"
    pending = {
        "user_id": str(user.id),
        "organization_id": str(user.organization_id),
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "token_endpoint": endpoints.token_endpoint,
    }
    try:
        await store_one_use(_STATE_PREFIX, state, pending, _STATE_TTL_SECONDS)
    except TokenStoreUnavailableError as exc:
        raise CloudLinkError("Sign-in is unavailable right now. Try again in a minute.") from exc
    query = urlencode(
        {
            "response_type": OAUTH_RESPONSE_TYPE,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": OAuthScope.MODELS.value,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": OAUTH_PKCE_METHOD,
        }
    )
    return f"{endpoints.authorization_endpoint}?{query}"


async def claim(state: str) -> Optional[dict]:
    """The pending attempt for *state*, once. None for an unknown or spent state."""
    if not state:
        return None
    try:
        return await consume_one_use(_STATE_PREFIX, state)
    except TokenStoreUnavailableError:
        return None


async def exchange(pending: dict, code: str) -> Optional[str]:
    """Trade the code for the platform key. None when the cloud says no."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": pending["redirect_uri"],
        "client_id": pending["client_id"],
        "code_verifier": pending["code_verifier"],
    }
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as http:
            response = await http.post(pending["token_endpoint"], data=form)
    except httpx.HTTPError as exc:
        logger.warning("Cloud link: token request failed: %s", type(exc).__name__)
        return None
    if response.status_code != 200:
        logger.warning("Cloud link: token request refused (%s)", response.status_code)
        return None
    try:
        key = response.json().get("access_token")
    except ValueError:
        return None
    return key if isinstance(key, str) and key.startswith("rh-") else None


def store_key(db: Session, pending: dict, key: str) -> None:
    """Save the key for the organization that started the link and offer its models."""
    platform_key_service.set_platform_api_key(db, pending["organization_id"], key)
    user = db.query(User).filter(User.id == pending["user_id"]).first()
    if user is not None and str(user.organization_id) == pending["organization_id"]:
        model_setup_service.adopt_platform_models(db, user)


def result_url(outcome: str) -> str:
    return f"{get_frontend_settings().url.rstrip('/')}/models?cloud_link={outcome}"
