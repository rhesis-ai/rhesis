"""Connect a tool by approving it on the provider's own page (OAuth 2.1).

Rhesis registers itself with the provider while connecting (RFC 7591), so an
install needs no client id or secret. The access token is stored in
``tool.credentials`` under the key a pasted token would use, and what renews it
in ``tool.oauth``, so everything that reads credentials works for both.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
import uuid
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

import httpx
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.constants import OAUTH_PKCE_METHOD, OAUTH_RESPONSE_TYPE
from rhesis.backend.app.auth.pkce import generate_pkce
from rhesis.backend.app.auth.used_token_store import (
    TokenStoreUnavailableError,
    consume_one_use,
    store_one_use,
)
from rhesis.backend.app.crud import tool as tool_crud
from rhesis.backend.app.services.connector import redis_client
from rhesis.backend.app.services.tool.exceptions import ToolConfigurationError
from rhesis.backend.app.services.tool.providers import ProviderManifest, get_manifest

logger = logging.getLogger(__name__)

#: The app page every provider sends the browser back to.
CALLBACK_PATH = "/tools/connect"

_CLIENT_NAME = "Rhesis"
_STATE_PREFIX = "tool_connect:"
_STATE_TTL_SECONDS = 600
_CLIENT_PREFIX = "tool_connect_client:"
#: Short enough to recover on its own if a provider forgets us.
_CLIENT_TTL_SECONDS = 24 * 60 * 60
_HTTP_TIMEOUT_SECONDS = 10.0
#: Renew this long before the token expires, so it outlives the call it is for.
_RENEW_BEFORE_SECONDS = 600


class ToolConnectError(Exception):
    """Connecting failed; ``message`` is one of our sentences, safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


async def _json(response: httpx.Response) -> dict[str, Any]:
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict):
        raise ValueError("expected a JSON object")
    return body


def _metadata_url(issuer: str) -> str:
    """RFC 8414 3.1: the well-known part goes between the host and the issuer's path."""
    url = urlsplit(issuer)
    return f"{url.scheme}://{url.netloc}/.well-known/oauth-authorization-server{url.path}"


async def _register(
    http: httpx.AsyncClient, endpoint: str, redirect_uri: str, scope: str
) -> dict[str, str]:
    """Register Rhesis with a provider. Some give a secret although we ask for none."""
    client = await _json(
        await http.post(
            endpoint,
            json={
                "client_name": _CLIENT_NAME,
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": [OAUTH_RESPONSE_TYPE],
                "token_endpoint_auth_method": "none",
                "scope": scope,
            },
        )
    )
    secret = client.get("client_secret")
    return {"client_id": client["client_id"], **({"client_secret": secret} if secret else {})}


async def _register_once_a_day(
    http: httpx.AsyncClient, endpoint: str, redirect_uri: str, scope: str
) -> dict[str, str]:
    """Like ``_register``, for providers that give no secret."""
    key = hashlib.sha256(json.dumps([endpoint, redirect_uri, scope]).encode()).hexdigest()
    manager = redis_client.redis_manager
    await manager.initialize()
    if not manager.is_available:
        raise TokenStoreUnavailableError("Token store temporarily unavailable")
    if known := await manager.client.get(_CLIENT_PREFIX + key):
        return {"client_id": known}
    client = await _register(http, endpoint, redirect_uri, scope)
    if "client_secret" not in client:
        await manager.client.set(_CLIENT_PREFIX + key, client["client_id"], ex=_CLIENT_TTL_SECONDS)
    return client


async def start(
    manifest: ProviderManifest,
    *,
    redirect_uri: str,
    organization_id: str,
    user_id: str,
    draft: dict[str, Any],
    write: bool = False,
) -> str:
    """Register with the provider and return its approval page.

    *draft* describes the tool to create, or names the one to reconnect. *write*
    asks for write access too.
    """
    auth = manifest.oauth
    if auth is None:
        raise ToolConnectError(f"{manifest.display_name} connects with a token.")
    if write and not auth.write_scope:
        raise ToolConnectError(f"Rhesis only reads from {manifest.display_name}.")
    # Some providers are only connected to write, so they ask for it from the start.
    write = write or auth.scope == auth.write_scope
    scope = auth.write_scope if write else auth.scope
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as http:
            server = await _json(await http.get(_metadata_url(auth.issuer)))
            # RFC 8414 3.3
            if str(server.get("issuer", "")).rstrip("/") != auth.issuer:
                raise ValueError("issuer mismatch")
            register = _register_once_a_day if auth.shares_registration else _register
            client = await register(http, server["registration_endpoint"], redirect_uri, scope)
        authorization_endpoint = server["authorization_endpoint"]
        token_endpoint = server["token_endpoint"]
    except (RedisError, TokenStoreUnavailableError) as exc:
        raise ToolConnectError("Connecting is unavailable right now. Try again soon.") from exc
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("Tool connect: %s did not register: %s", manifest.key, type(exc).__name__)
        raise ToolConnectError(f"Could not reach {manifest.display_name}. Try again.") from exc

    verifier, challenge = generate_pkce()
    state = secrets.token_urlsafe(32)
    pending = {
        "provider": manifest.key,
        "organization_id": organization_id,
        "user_id": user_id,
        "draft": draft,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        **client,
        "token_endpoint": token_endpoint,
        "write": write,
    }
    try:
        await store_one_use(_STATE_PREFIX, state, pending, _STATE_TTL_SECONDS)
    except TokenStoreUnavailableError as exc:
        raise ToolConnectError("Connecting is unavailable right now. Try again soon.") from exc
    query = urlencode(
        {
            "response_type": OAUTH_RESPONSE_TYPE,
            "client_id": client["client_id"],
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": OAUTH_PKCE_METHOD,
            "resource": auth.resource_for(write),
        }
    )
    return f"{authorization_endpoint}?{query}"


async def claim(state: str, *, organization_id: str, user_id: str) -> dict[str, Any]:
    """The pending attempt for *state*, once, for the person who started it.

    Checking the person stops someone from sending a colleague their own approval
    link and collecting the colleague's account.
    """
    try:
        pending = await consume_one_use(_STATE_PREFIX, state) if state else None
    except TokenStoreUnavailableError as exc:
        raise ToolConnectError("Connecting is unavailable right now. Try again soon.") from exc
    if (
        pending is None
        or pending["user_id"] != user_id
        or pending["organization_id"] != organization_id
    ):
        raise ToolConnectError("This connection attempt has expired. Start again from Tools.")
    return pending


async def exchange(pending: dict[str, Any], code: str, issuer: Optional[str]) -> dict[str, Any]:
    """Trade the approval code for tokens."""
    manifest = get_manifest(pending["provider"])
    auth = manifest.oauth
    failed = f"{manifest.display_name} did not complete the connection. Try again."
    # RFC 9207: the answer must come from the server we asked.
    if issuer and issuer.rstrip("/") != auth.issuer:
        raise ToolConnectError(failed)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": pending["redirect_uri"],
        **_client_of(pending),
        "code_verifier": pending["code_verifier"],
        "resource": auth.resource_for(pending["write"]),
    }
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as http:
            tokens = await _json(await http.post(pending["token_endpoint"], data=form))
        stored = _stored(auth.credential_key, tokens, pending)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("Tool connect: %s gave no token: %s", manifest.key, type(exc).__name__)
        raise ToolConnectError(failed) from exc
    # People can turn write access down on the provider's page.
    granted = str(tokens.get("scope", auth.write_scope))
    if pending["write"] and "write" in auth.write_scope and "write" not in granted:
        raise ToolConnectError(
            f"{manifest.display_name} gave Rhesis read-only access, so nothing was "
            "changed. Approve write access to create issues."
        )
    return stored


def _client_of(connection: dict[str, Any]) -> dict[str, str]:
    """How Rhesis identifies itself when asking for tokens."""
    return {key: connection[key] for key in ("client_id", "client_secret") if key in connection}


def _stored(
    credential_key: str, tokens: dict[str, Any], connection: dict[str, Any]
) -> dict[str, Any]:
    """The ``credentials`` and ``oauth`` column values for a token response."""
    expires_in = tokens.get("expires_in")
    return {
        "credentials": {credential_key: tokens["access_token"]},
        "oauth": {
            **_client_of(connection),
            "token_endpoint": connection["token_endpoint"],
            # A provider that does not rotate the refresh token leaves it out.
            "refresh_token": tokens.get("refresh_token") or connection.get("refresh_token"),
            "expires_at": int(time.time()) + int(expires_in) if expires_in else None,
            "write": connection.get("write", False),
        },
    }


def save(db: Session, pending: dict[str, Any], stored: dict[str, Any]) -> schemas.Tool:
    """Create the tool, or give an existing one its new tokens."""
    organization_id, user_id = pending["organization_id"], pending["user_id"]
    draft = pending["draft"]
    if tool_id := draft.get("tool_id"):
        tool = tool_crud.get_tool(db, uuid.UUID(tool_id), organization_id, user_id)
        if tool is None:
            raise ToolConnectError("This tool no longer exists.")
        tool.credentials = json.dumps(stored["credentials"])
    else:
        tool = tool_crud.create_tool(
            db,
            schemas.ToolCreate(**draft, credentials=stored["credentials"]),
            organization_id,
            user_id,
        )
    tool.oauth = json.dumps(stored["oauth"])
    db.flush()
    # Read here: the caller is on the event loop, where a lazy load would block.
    return schemas.Tool.model_validate(tool)


def _needs_renewal(connection: dict[str, Any]) -> bool:
    expires_at = connection.get("expires_at")
    return expires_at is not None and expires_at - time.time() < _RENEW_BEFORE_SECONDS


def renew_if_needed(db: Session, tool: models.Tool) -> None:
    """Give *tool* a new access token when the current one is about to expire.

    Commits, because the provider may drop the old refresh token as soon as it
    is used, and to let go of the row before the work the token is for starts.
    Makes a blocking request, so keep it off the event loop.
    """
    if not tool.oauth or not _needs_renewal(json.loads(tool.oauth)):
        return
    # One worker renews; the others wait here and find it done.
    tool_crud.lock_tool(db, tool)
    connection = json.loads(tool.oauth) if tool.oauth else {}
    if not _needs_renewal(connection):
        db.commit()
        return

    manifest = get_manifest(tool.tool_provider_type.type_value)
    auth = manifest.oauth
    try:
        response = httpx.post(
            connection["token_endpoint"],
            data={
                "grant_type": "refresh_token",
                "refresh_token": connection["refresh_token"] or "",
                **_client_of(connection),
                "resource": auth.resource_for(connection.get("write", False)),
            },
            timeout=_HTTP_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        stored = _stored(auth.credential_key, response.json(), connection)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        logger.warning("Tool %s: renewing its access failed: %s", tool.id, type(exc).__name__)
        if connection["expires_at"] > time.time():
            db.commit()
            return
        refused = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500
        raise ToolConfigurationError(
            f"Rhesis no longer has access to {manifest.display_name}. "
            "Open the connection on the Tools page and reconnect it."
            if refused
            else f"Could not reach {manifest.display_name} to renew access. Try again."
        ) from exc

    tool_crud.store_renewed_access(
        db,
        tool,
        credentials=json.dumps(stored["credentials"]),
        oauth=json.dumps(stored["oauth"]),
    )
    db.commit()
    db.refresh(tool)
