"""The OAuth 2.1 authorization server behind browser sign-in.

Coding agents, the ``rhesis`` CLI and a local instance's cloud link sign in here
with the authorization code grant and PKCE. The design is in
``playground/mcp-oauth/README.md``; the two traps it names are handled here:
every access token carries ``azp``, ``aud`` and ``epoch`` (``create_session_token``
then enforces audience and revocation), and every access token carries its
grant, which authentication re-checks on each request.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional
from urllib.parse import urlencode, urlsplit

from fastapi import HTTPException
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.constants import (
    LOCAL_INSTANCE_ISSUED_FOR,
    LOCAL_INSTANCE_KEY_DAYS,
    OAUTH_CODE_TTL_SECONDS,
    OAUTH_PKCE_METHOD,
    OAUTH_REFRESH_CLIENT_PREFIX,
    OAUTH_RESPONSE_TYPE,
    OAuthError,
    OAuthScope,
)
from rhesis.backend.app.auth.oauth_clients import (
    LOOPBACK_HOSTS,
    OAuthClient,
    OAuthClientError,
    is_local_instance_client,
    redirect_uri_allowed,
    resolve_client,
    same_origin_as_issuer,
)
from rhesis.backend.app.auth.refresh_token_utils import (
    _hash_token,
    create_refresh_token,
    verify_and_rotate_refresh_token,
)
from rhesis.backend.app.auth.token_utils import (
    RHESIS_TOKEN_AUDIENCE,
    create_session_token,
    get_access_token_expire_minutes,
)
from rhesis.backend.app.auth.used_token_store import (
    TokenStoreUnavailableError,
    consume_one_use,
    store_one_use,
)
from rhesis.backend.app.config.settings import get_auth_settings
from rhesis.backend.app.crud import oauth_grant as grant_crud
from rhesis.backend.app.crud import token as token_crud
from rhesis.backend.app.models.oauth_grant import OAuthGrant
from rhesis.backend.app.models.refresh_token import RefreshToken
from rhesis.backend.app.models.user import User

logger = logging.getLogger(__name__)

_CODE_PREFIX = "oauth_code:"
# RFC 7636 4.1: 43-128 characters from the unreserved set.
_PKCE_VALUE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")
LOCAL_INSTANCE_TOKEN_NAME = "Local Rhesis instance"
#: The routes a local instance calls on the cloud with its platform key.
CLOUD_LINK_ROUTES: tuple[tuple[str, str], ...] = (
    ("POST", "/services/generate/content"),
    ("POST", "/services/generate/embedding"),
    ("GET", "/users/settings"),
)


class OAuthFailure(Exception):
    """An error for the client. ``redirectable`` errors go back to its redirect URI."""

    def __init__(self, error: OAuthError, description: str = "", *, redirectable: bool = False):
        super().__init__(description or error.value)
        self.error = error
        self.description = description
        self.redirectable = redirectable
        # Known once the client is; the consent page only redirects on its own for ours.
        self.first_party = False


# ---------------------------------------------------------------------------
# Issuer


def issuer_for(scheme: str, netloc: str) -> Optional[str]:
    """The issuer: the configured public API URL, else a loopback request's own origin.

    A deployment that has not set ``RHESIS_PUBLIC_API_URL`` gets no issuer rather
    than one built from a ``Host`` header an attacker could choose.
    """
    configured = get_auth_settings().public_api_url
    if configured:
        return configured
    if scheme == "http" and urlsplit(f"//{netloc}").hostname in LOOPBACK_HOSTS:
        return f"http://{netloc}"
    return None


def www_authenticate(issuer: Optional[str]) -> Optional[str]:
    """The challenge on an unauthenticated MCP request that starts browser sign-in."""
    if issuer is None:
        return None
    metadata = f"{issuer}/.well-known/oauth-protected-resource/mcp"
    return f'Bearer resource_metadata="{metadata}", scope="{OAuthScope.FULL.value}"'


def protected_resource_metadata(issuer: str) -> dict:
    return {
        "resource": f"{issuer}/mcp",
        "authorization_servers": [issuer],
        "scopes_supported": [OAuthScope.FULL.value],
        "bearer_methods_supported": ["header"],
        "resource_name": "Rhesis",
    }


def authorization_server_metadata(issuer: str, frontend_url: str) -> dict:
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{frontend_url.rstrip('/')}/oauth/authorize",
        "token_endpoint": f"{issuer}/oauth/token",
        "revocation_endpoint": f"{issuer}/oauth/revoke",
        "response_types_supported": [OAUTH_RESPONSE_TYPE],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": [OAUTH_PKCE_METHOD],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [OAuthScope.FULL.value, OAuthScope.MODELS.value],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    }


# ---------------------------------------------------------------------------
# Authorize


@dataclass
class AuthorizeRequest:
    client_id: str = ""
    redirect_uri: str = ""
    response_type: str = ""
    code_challenge: str = ""
    code_challenge_method: str = ""
    state: Optional[str] = None
    scope: Optional[str] = None
    resource: Optional[str] = None


@dataclass
class ValidAuthorize:
    request: AuthorizeRequest
    client: OAuthClient
    scopes: list[OAuthScope] = field(default_factory=list)

    @property
    def scope_string(self) -> str:
        return " ".join(s.value for s in self.scopes)


def _redirect(redirect_uri: str, params: dict) -> str:
    separator = "&" if urlsplit(redirect_uri).query else "?"
    return f"{redirect_uri}{separator}{urlencode({k: v for k, v in params.items() if v})}"


def error_redirect(request: AuthorizeRequest, failure: OAuthFailure, issuer: str) -> str:
    return _redirect(
        request.redirect_uri,
        {"error": failure.error.value, "state": request.state, "iss": issuer},
    )


def _parse_scopes(scope: Optional[str], client: OAuthClient) -> list[OAuthScope]:
    if not scope or not scope.strip():
        default = OAuthScope.MODELS if OAuthScope.MODELS in client.scopes else OAuthScope.FULL
        return [default]
    scopes: list[OAuthScope] = []
    for name in scope.split():
        try:
            parsed = OAuthScope(name)
        except ValueError:
            raise OAuthFailure(OAuthError.INVALID_SCOPE, f"unknown scope {name}", redirectable=True)
        if parsed not in client.scopes:
            raise OAuthFailure(OAuthError.INVALID_SCOPE, "scope not allowed", redirectable=True)
        if parsed not in scopes:
            scopes.append(parsed)
    # full already includes read; keep the token's scope claim unambiguous.
    if OAuthScope.FULL in scopes:
        return [OAuthScope.FULL]
    return scopes


def _check_resource(resource: Optional[str], issuer: str) -> None:
    """RFC 8707: a token is only ever for this API, so only its own URLs are accepted."""
    if not resource:
        return
    parts = urlsplit(resource)
    if parts.path.rstrip("/") not in ("", "/mcp") or parts.query or parts.fragment:
        raise OAuthFailure(OAuthError.INVALID_TARGET, "unknown resource", redirectable=True)
    if not same_origin_as_issuer(resource, issuer):
        raise OAuthFailure(OAuthError.INVALID_TARGET, "unknown resource", redirectable=True)


async def validate_authorize(request: AuthorizeRequest, issuer: str) -> ValidAuthorize:
    """Check an authorization request. Client and redirect errors are never redirected."""
    try:
        client = await resolve_client(request.client_id, issuer)
    except OAuthClientError as exc:
        raise OAuthFailure(OAuthError.INVALID_CLIENT, str(exc)) from exc
    if not redirect_uri_allowed(client, request.redirect_uri):
        raise OAuthFailure(OAuthError.INVALID_REQUEST, "redirect_uri is not registered")
    try:
        return _validate_request(request, client, issuer)
    except OAuthFailure as failure:
        failure.first_party = client.first_party
        raise


def _validate_request(
    request: AuthorizeRequest, client: OAuthClient, issuer: str
) -> ValidAuthorize:
    if request.response_type != OAUTH_RESPONSE_TYPE:
        raise OAuthFailure(OAuthError.UNSUPPORTED_RESPONSE_TYPE, redirectable=True)
    if request.code_challenge_method != OAUTH_PKCE_METHOD or not _PKCE_VALUE.match(
        request.code_challenge or ""
    ):
        raise OAuthFailure(OAuthError.INVALID_REQUEST, "PKCE S256 is required", redirectable=True)
    _check_resource(request.resource, issuer)
    return ValidAuthorize(
        request=request, client=client, scopes=_parse_scopes(request.scope, client)
    )


@dataclass
class Approval:
    """What the decision route needs: the code to hand out and the grant to record."""

    code: str
    grant_id: Optional[uuid.UUID]
    redirect_to: str


async def issue_code(user: User, valid: ValidAuthorize, issuer: str) -> Approval:
    """Store a one-use code for an approved request. The caller then records the grant.

    The code names the grant before the row exists; a code whose grant never got
    written fails at the token endpoint, so the two can't drift into a usable state.
    """
    request = valid.request
    grant_id = None if is_local_instance_client(valid.client.client_id, issuer) else uuid.uuid4()
    code = secrets.token_urlsafe(32)
    payload = {
        "client_id": valid.client.client_id,
        "redirect_uri": request.redirect_uri,
        "code_challenge": request.code_challenge,
        "scope": valid.scope_string,
        "resource": request.resource,
        "user_id": str(user.id),
        "grant_id": str(grant_id) if grant_id else None,
    }
    try:
        await store_one_use(_CODE_PREFIX, code, payload, OAUTH_CODE_TTL_SECONDS)
    except TokenStoreUnavailableError:
        raise OAuthFailure(OAuthError.TEMPORARILY_UNAVAILABLE, redirectable=True)
    redirect_to = _redirect(
        request.redirect_uri, {"code": code, "state": request.state, "iss": issuer}
    )
    return Approval(code=code, grant_id=grant_id, redirect_to=redirect_to)


def record_grant(db: Session, user: User, valid: ValidAuthorize, grant_id: uuid.UUID) -> None:
    grant_crud.create_grant(
        db,
        grant_id=grant_id,
        user_id=user.id,
        client_id=valid.client.client_id,
        client_name=valid.client.name,
        scope=valid.scope_string,
    )
    logger.info("OAuth consent: user %s approved client %s", user.id, valid.client.client_id)


# ---------------------------------------------------------------------------
# Token endpoint


def _pkce_matches(verifier: str, challenge: str) -> bool:
    if not _PKCE_VALUE.match(verifier or ""):
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return hmac.compare_digest(computed, challenge)


def _active_user(db: Session, user_id) -> User:
    user = db.query(User).filter(User.id == user_id).first()
    if user is None or user.is_active is False or not user.organization_id:
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    return user


def _active_grant(db: Session, grant_id, *, user_id=None, client_id=None) -> OAuthGrant:
    try:
        grant_uuid = uuid.UUID(str(grant_id))
    except ValueError:
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    grant = grant_crud.get_grant(db, grant_uuid)
    if grant is None or not grant.is_active:
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    if user_id is not None and str(grant.user_id) != str(user_id):
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    if client_id is not None and grant.client_id != client_id:
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    return grant


def _access_token(user: User, grant: OAuthGrant) -> dict:
    token = create_session_token(
        user,
        azp=grant.client_id,
        aud=RHESIS_TOKEN_AUDIENCE,
        scope=grant.scope,
        jti=str(uuid.uuid4()),
        epoch=grant.token_epoch,
        grant=str(grant.id),
    )
    return {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": get_access_token_expire_minutes() * 60,
        "scope": grant.scope,
    }


def _route_capabilities(routes: Iterable, wanted: Iterable[tuple[str, str]]) -> list[str]:
    from rhesis.backend.app.auth.capabilities import get_capability_for_route

    wanted_set = set(wanted)
    capabilities = set()
    for route in routes:
        methods = getattr(route, "methods", None) or set()
        path = getattr(route, "path", "")
        if any((method, path) in wanted_set for method in methods):
            capability = get_capability_for_route(route)
            if capability:
                capabilities.add(capability)
    return sorted(capabilities)


def _local_instance_token(db: Session, user: User, routes: Iterable) -> dict:
    """An ``rh-`` key a local instance stores as its platform key: model routes only.

    It expires, and a new link replaces the old key, because without EE RBAC its scopes
    are not enforced and it is as strong as the user's own key.
    """
    token_crud.revoke_issued_tokens(db, LOCAL_INSTANCE_ISSUED_FOR, user.id)
    value = token_crud.mint_api_token(
        db,
        user,
        LOCAL_INSTANCE_TOKEN_NAME,
        scopes=_route_capabilities(routes, CLOUD_LINK_ROUTES),
        issued_for=LOCAL_INSTANCE_ISSUED_FOR,
        expires_at=datetime.now(timezone.utc) + timedelta(days=LOCAL_INSTANCE_KEY_DAYS),
    )
    return {"access_token": value, "token_type": "Bearer", "scope": OAuthScope.MODELS.value}


@dataclass
class TokenRequest:
    grant_type: str = ""
    code: str = ""
    redirect_uri: str = ""
    client_id: str = ""
    code_verifier: str = ""
    refresh_token: str = ""
    resource: Optional[str] = None


async def consume_code(form: TokenRequest) -> dict:
    """Spend the code. It is gone whether or not the rest of the request checks out."""
    if not (form.code and form.redirect_uri and form.client_id and form.code_verifier):
        raise OAuthFailure(OAuthError.INVALID_REQUEST)
    try:
        payload = await consume_one_use(_CODE_PREFIX, form.code)
    except TokenStoreUnavailableError:
        raise OAuthFailure(OAuthError.TEMPORARILY_UNAVAILABLE)
    if payload is None:
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    return payload


def exchange_code(
    db: Session, form: TokenRequest, payload: dict, issuer: str, routes: Iterable
) -> dict:
    """``grant_type=authorization_code`` once the code is spent: bindings, PKCE, tokens."""
    if not (
        hmac.compare_digest(str(payload.get("client_id", "")), form.client_id)
        and hmac.compare_digest(str(payload.get("redirect_uri", "")), form.redirect_uri)
        and _pkce_matches(form.code_verifier, str(payload.get("code_challenge", "")))
    ):
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    if form.resource:
        _check_resource(form.resource, issuer)
        if payload.get("resource") and form.resource.rstrip("/") != payload["resource"].rstrip("/"):
            raise OAuthFailure(OAuthError.INVALID_TARGET)
    user = _active_user(db, payload.get("user_id"))
    if is_local_instance_client(form.client_id, issuer):
        return _local_instance_token(db, user, routes)
    grant = _active_grant(db, payload.get("grant_id"), user_id=user.id, client_id=form.client_id)
    response = _access_token(user, grant)
    response["refresh_token"] = create_refresh_token(
        db,
        user_id=str(user.id),
        client_id=f"{OAUTH_REFRESH_CLIENT_PREFIX}{grant.id}",
        scope=grant.scope,
    )
    grant.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return response


def _grant_id_of_refresh_row(row: Optional[RefreshToken]) -> Optional[str]:
    if row is None or not (row.client_id or "").startswith(OAUTH_REFRESH_CLIENT_PREFIX):
        return None
    return row.client_id[len(OAUTH_REFRESH_CLIENT_PREFIX) :]


def _refresh_row(db: Session, raw_token: str) -> Optional[RefreshToken]:
    return db.query(RefreshToken).filter(RefreshToken.token_hash == _hash_token(raw_token)).first()


def refresh(db: Session, form: TokenRequest) -> dict:
    """``grant_type=refresh_token``: rotate, with reuse detection, for the grant's own client."""
    if not (form.refresh_token and form.client_id):
        raise OAuthFailure(OAuthError.INVALID_REQUEST)
    grant_id = _grant_id_of_refresh_row(_refresh_row(db, form.refresh_token))
    if grant_id is None:
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    # Checked before rotating, so another client can't spend this client's token.
    grant = _active_grant(db, grant_id, client_id=form.client_id)
    try:
        old_row, new_refresh = verify_and_rotate_refresh_token(db, form.refresh_token)
    except HTTPException:
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    user = _active_user(db, old_row.user_id)
    if str(grant.user_id) != str(user.id):
        db.rollback()
        raise OAuthFailure(OAuthError.INVALID_GRANT)
    response = _access_token(user, grant)
    response["refresh_token"] = new_refresh
    grant.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return response


# ---------------------------------------------------------------------------
# Revocation


def revoke_grant(db: Session, grant: OAuthGrant) -> None:
    grant_crud.revoke_grant(db, grant)
    logger.info("OAuth grant %s revoked for user %s", grant.id, grant.user_id)


def revoke_token(db: Session, token: str, client_id: Optional[str]) -> None:
    """RFC 7009 for refresh tokens: revoke the grant behind it. Unknown tokens are ignored."""
    grant_id = _grant_id_of_refresh_row(_refresh_row(db, token)) if token else None
    if grant_id is None:
        return
    try:
        grant = _active_grant(db, grant_id, client_id=client_id or None)
    except OAuthFailure:
        return
    revoke_grant(db, grant)


def list_grants(db: Session, user: User) -> list[OAuthGrant]:
    return grant_crud.list_active_grants(db, user.id)


def revoke_user_grant(db: Session, user: User, grant_id: uuid.UUID) -> bool:
    grant = grant_crud.get_active_user_grant(db, user.id, grant_id)
    if grant is None:
        return False
    revoke_grant(db, grant)
    return True
