"""Browser sign-in: the OAuth 2.1 authorization server for coding agents and the CLI.

The consent page itself is on the frontend (``<FRONTEND_URL>/oauth/authorize``);
it calls ``/oauth/authorize/preview`` and ``/oauth/authorize/decision`` through
the BFF. Clients talk to the discovery documents and the token endpoint here.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from functools import partial
from typing import Optional
from urllib.parse import parse_qs, urlsplit

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.constants import OAuthError, OAuthGrantType
from rhesis.backend.app.auth.oauth_clients import (
    CLI_CLIENT_PATH,
    LOCAL_INSTANCE_CLIENT_PATH,
    first_party_clients,
)
from rhesis.backend.app.auth.user_utils import require_interactive_user
from rhesis.backend.app.config.settings import get_frontend_settings
from rhesis.backend.app.dependencies import (
    OffLoopSession,
    get_db_session,
    get_off_loop_db_session,
)
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services import oauth_server
from rhesis.backend.app.services.oauth_server import (
    AuthorizeRequest,
    OAuthFailure,
    TokenRequest,
)
from rhesis.backend.app.utils.rate_limit import (
    OAUTH_AUTHORIZE_LIMIT,
    OAUTH_TOKEN_LIMIT,
    OAUTH_TOKEN_PER_CLIENT_LIMIT,
    get_real_ip,
    hit_post_parse_limit,
    limiter,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["oauth"])

_MAX_FORM_BYTES = 16 * 1024
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_STATUS = {
    OAuthError.INVALID_CLIENT: status.HTTP_401_UNAUTHORIZED,
    OAuthError.TEMPORARILY_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
}


def _issuer(request: Request) -> str:
    issuer = oauth_server.issuer_for(request.url.scheme, request.url.netloc)
    if issuer is None:
        # Not configured on a non-loopback host: look like any unknown route.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return issuer


def _oauth_error(failure: OAuthFailure) -> JSONResponse:
    """RFC 6749 5.2: the code only, so a failure says nothing about why."""
    return JSONResponse(
        {"error": failure.error.value},
        status_code=_STATUS.get(failure.error, status.HTTP_400_BAD_REQUEST),
        headers=_NO_STORE,
    )


# ---------------------------------------------------------------------------
# Discovery


@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
@router.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
def protected_resource(request: Request) -> dict:
    return oauth_server.protected_resource_metadata(_issuer(request))


@router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
def authorization_server(request: Request) -> dict:
    return oauth_server.authorization_server_metadata(_issuer(request), get_frontend_settings().url)


@router.get(CLI_CLIENT_PATH, include_in_schema=False)
@router.get(LOCAL_INSTANCE_CLIENT_PATH, include_in_schema=False)
def first_party_client(request: Request) -> dict:
    issuer = _issuer(request)
    return first_party_clients(issuer)[f"{issuer}{request.url.path}"].document()


# ---------------------------------------------------------------------------
# Consent (called by the frontend page through the BFF)


class AuthorizeParams(BaseModel):
    client_id: str = Field("", max_length=2048)
    redirect_uri: str = Field("", max_length=2048)
    response_type: str = Field("", max_length=32)
    code_challenge: str = Field("", max_length=128)
    code_challenge_method: str = Field("", max_length=16)
    state: Optional[str] = Field(None, max_length=1024)
    scope: Optional[str] = Field(None, max_length=255)
    resource: Optional[str] = Field(None, max_length=2048)

    def to_request(self) -> AuthorizeRequest:
        return AuthorizeRequest(**self.model_dump())


class DecisionParams(AuthorizeParams):
    approve: bool


def _require_json(request: Request) -> None:
    """A cross-site form post can't send JSON without a preflight, so insist on it."""
    if not request.headers.get("content-type", "").lower().startswith("application/json"):
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE)


def _consent_error(failure: OAuthFailure) -> JSONResponse:
    return JSONResponse(
        {"error": failure.error.value, "error_description": failure.description},
        status_code=status.HTTP_400_BAD_REQUEST,
    )


@router.post("/oauth/authorize/preview")
@limiter.limit(OAUTH_AUTHORIZE_LIMIT)
async def authorize_preview(
    request: Request,
    params: AuthorizeParams,
    current_user: User = Depends(require_interactive_user),
):
    """Check an authorization request and say who is asking for what."""
    _require_json(request)
    issuer = _issuer(request)
    try:
        valid = await oauth_server.validate_authorize(params.to_request(), issuer)
    except OAuthFailure as failure:
        if failure.redirectable:
            # The page sends the browser back on its own only for first-party clients;
            # for others it shows the error with a link.
            return {
                "redirect_to": oauth_server.error_redirect(params.to_request(), failure, issuer),
                "error": failure.error.value,
                "first_party": failure.first_party,
            }
        return _consent_error(failure)
    return {
        "client": {
            "id": valid.client.client_id,
            # Where the client's document lives: the one name a client can't choose.
            "host": urlsplit(valid.client.client_id).netloc,
            "name": valid.client.name,
            "uri": valid.client.uri,
            "first_party": valid.client.first_party,
        },
        "redirect_uri": params.redirect_uri,
        "scopes": [scope.value for scope in valid.scopes],
    }


@router.post("/oauth/authorize/decision")
@limiter.limit(OAUTH_AUTHORIZE_LIMIT)
async def authorize_decision(
    request: Request,
    params: DecisionParams,
    db: OffLoopSession = Depends(get_off_loop_db_session),
    current_user: User = Depends(require_interactive_user),
):
    """Approve or refuse. Only a person signed in to the app can approve, never a token."""
    _require_json(request)
    if not current_user.organization_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No organization")
    issuer = _issuer(request)
    authorize = AuthorizeParams(**params.model_dump(exclude={"approve"})).to_request()
    try:
        valid = await oauth_server.validate_authorize(authorize, issuer)
        if not params.approve:
            raise OAuthFailure(OAuthError.ACCESS_DENIED, redirectable=True)
        approval = await oauth_server.issue_code(current_user, valid, issuer)
    except OAuthFailure as failure:
        if failure.redirectable:
            return {"redirect_to": oauth_server.error_redirect(authorize, failure, issuer)}
        return _consent_error(failure)
    if approval.grant_id is not None:
        await anyio.to_thread.run_sync(
            oauth_server.record_grant, db, current_user, valid, approval.grant_id
        )
    return {"redirect_to": approval.redirect_to}


# ---------------------------------------------------------------------------
# Token and revocation endpoints (public, form bodies)


async def _read_form(request: Request) -> dict[str, str]:
    """Parse a capped ``application/x-www-form-urlencoded`` body; repeated fields are refused."""
    if (
        not request.headers.get("content-type", "")
        .lower()
        .startswith("application/x-www-form-urlencoded")
    ):
        raise OAuthFailure(OAuthError.INVALID_REQUEST)
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MAX_FORM_BYTES:
            raise OAuthFailure(OAuthError.INVALID_REQUEST)
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True)
    except UnicodeDecodeError:
        raise OAuthFailure(OAuthError.INVALID_REQUEST)
    if any(len(values) > 1 for values in parsed.values()):
        raise OAuthFailure(OAuthError.INVALID_REQUEST)
    # Client authentication other than "none" is not offered.
    if request.headers.get("authorization") or "client_secret" in parsed:
        raise OAuthFailure(OAuthError.INVALID_CLIENT)
    return {name: values[0] for name, values in parsed.items()}


def _token_request(form: dict[str, str]) -> TokenRequest:
    return TokenRequest(
        grant_type=form.get("grant_type", ""),
        code=form.get("code", ""),
        redirect_uri=form.get("redirect_uri", ""),
        client_id=form.get("client_id", ""),
        code_verifier=form.get("code_verifier", ""),
        refresh_token=form.get("refresh_token", ""),
        resource=form.get("resource") or None,
    )


@router.post("/oauth/token", include_in_schema=False)
@limiter.limit(OAUTH_TOKEN_LIMIT)
async def token(request: Request, db: OffLoopSession = Depends(get_off_loop_db_session)):
    issuer = _issuer(request)
    try:
        form = _token_request(await _read_form(request))
        # Per client and address: one client id is shared by every user of an agent.
        hit_post_parse_limit(
            OAUTH_TOKEN_PER_CLIENT_LIMIT,
            namespace="oauth-token:client",
            key=f"{form.client_id}|{get_real_ip(request)}",
        )
        if form.grant_type == OAuthGrantType.AUTHORIZATION_CODE.value:
            payload = await oauth_server.consume_code(form)
            body = await anyio.to_thread.run_sync(
                partial(oauth_server.exchange_code, db, form, payload, issuer, request.app.routes)
            )
        elif form.grant_type == OAuthGrantType.REFRESH_TOKEN.value:
            body = await anyio.to_thread.run_sync(oauth_server.refresh, db, form)
        else:
            raise OAuthFailure(OAuthError.UNSUPPORTED_GRANT_TYPE)
    except OAuthFailure as failure:
        logger.info(
            "OAuth token request refused (%s) from %s", failure.error.value, get_real_ip(request)
        )
        return _oauth_error(failure)
    return JSONResponse(body, headers=_NO_STORE)


@router.post("/oauth/revoke", include_in_schema=False)
@limiter.limit(OAUTH_TOKEN_LIMIT)
async def revoke(request: Request, db: OffLoopSession = Depends(get_off_loop_db_session)):
    """RFC 7009: 200 whatever the token was, so the answer reveals nothing."""
    _issuer(request)
    try:
        form = await _read_form(request)
    except OAuthFailure as failure:
        return _oauth_error(failure)
    await anyio.to_thread.run_sync(
        oauth_server.revoke_token, db, form.get("token", ""), form.get("client_id")
    )
    return Response(status_code=status.HTTP_200_OK, headers=_NO_STORE)


# ---------------------------------------------------------------------------
# The signed-in user's grants


class GrantRead(BaseModel):
    id: uuid.UUID
    client_id: str
    client_name: str
    scope: str
    created_at: datetime
    last_used_at: Optional[datetime] = None


@router.get("/oauth/grants", response_model=list[GrantRead])
def list_grants(
    db: Session = Depends(get_db_session),
    current_user: User = Depends(require_interactive_user),
):
    """Apps this person signed in to with their browser."""
    return [
        GrantRead(
            id=grant.id,
            client_id=grant.client_id,
            client_name=grant.client_name,
            scope=grant.scope,
            created_at=grant.created_at,
            last_used_at=grant.last_used_at,
        )
        for grant in oauth_server.list_grants(db, current_user)
    ]


@router.delete("/oauth/grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_grant(
    grant_id: uuid.UUID,
    db: Session = Depends(get_db_session),
    current_user: User = Depends(require_interactive_user),
):
    """Sign an app out. Its tokens stop working on their next request."""
    if not oauth_server.revoke_user_grant(db, current_user, grant_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grant not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
