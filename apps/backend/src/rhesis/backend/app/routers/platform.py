"""Rhesis platform API key management.

All endpoints are gated by :func:`require_rhesis_key_enabled` (they 404 when
ENABLE_RHESIS_KEY is not set, preventing enumeration) and by ``require_current_user_or_token``.
The organization is always resolved from the authenticated user, so a caller
can only read or write their own organization's platform key. The raw key is
never returned by any response.

PUT/DELETE additionally require ``Permission.Platform.MANAGE`` (owner-only,
even on a community deployment with no EE role provider -- see the PDP's
org-owner fallback) via the ``apply_authz_backstop`` PEP, since they mutate a
credential shared by the whole organization. GET is read-only and exposes no
more than a masked key suffix, so it stays open to any authenticated member.
"""

import logging

import anyio
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.feature_gates import require_rhesis_key_enabled
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.dependencies import (
    OffLoopSession,
    get_db_session,
    get_off_loop_db_session,
)
from rhesis.backend.app.error_handlers import PublicHTTPException
from rhesis.backend.app.models.user import User
from rhesis.backend.app.schemas.platform import PlatformKeyStatus, PlatformKeyUpdate
from rhesis.backend.app.services import cloud_link as cloud_link_service
from rhesis.backend.app.services import model_setup as model_setup_service
from rhesis.backend.app.services import oauth_server
from rhesis.backend.app.services import platform_key as platform_key_service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/platform",
    tags=["platform"],
    dependencies=[Depends(require_rhesis_key_enabled)],
    responses={404: {"description": "Not found"}},
    # Keep these out of the OpenAPI schema when the feature is disabled so they
    # are not enumerable. require_rhesis_key_enabled enforces 404 regardless.
    include_in_schema=False,
)


@router.get("/rhesis-key", response_model=PlatformKeyStatus)
def read_rhesis_key_status(
    db: Session = Depends(get_db_session),
    current_user: User = Depends(require_current_user_or_token),
) -> PlatformKeyStatus:
    """Return the org platform key status (never the raw key).

    Uses ``refresh=True`` for an on-demand, TTL-bounded re-probe: the status
    page gets fresh data, but repeated loads within the cache window still read
    the cached result rather than re-hitting the network.
    """
    status = platform_key_service.get_platform_key_status(
        db, current_user.organization_id, refresh=True
    )
    return PlatformKeyStatus(**status)


@router.put(
    "/rhesis-key", response_model=PlatformKeyStatus, **capability(Permission.Platform.MANAGE)
)
def set_rhesis_key(
    payload: PlatformKeyUpdate,
    db: Session = Depends(get_db_session),
    current_user: User = Depends(require_current_user_or_token),
) -> PlatformKeyStatus:
    """Store the org platform key (encrypted) and return its validated status."""
    try:
        status = platform_key_service.set_platform_api_key(
            db, current_user.organization_id, payload.key
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    model_setup_service.adopt_platform_models(db, current_user)
    return PlatformKeyStatus(**status)


@router.post("/cloud_link/start", **capability(Permission.Platform.MANAGE))
async def start_cloud_link(
    request: Request,
    current_user: User = Depends(require_current_user_or_token),
) -> dict:
    """Start signing this instance in to Rhesis cloud; the browser goes to the URL returned."""
    local_issuer = oauth_server.issuer_for(request.url.scheme, request.url.netloc)
    try:
        authorize_url = await cloud_link_service.start(current_user, local_issuer)
    except cloud_link_service.CloudLinkError as e:
        # Our own fixed sentences, never an exception's text.
        raise PublicHTTPException(status_code=502, detail=e.message) from e
    return {"authorize_url": authorize_url}


@router.get("/cloud_link/callback")
async def cloud_link_callback(
    request: Request,
    state: str = "",
    code: str = "",
    error: str = "",
    db: OffLoopSession = Depends(get_off_loop_db_session),
) -> RedirectResponse:
    """Where Rhesis cloud sends the browser back. Public: the one-use state is the check."""
    pending = await cloud_link_service.claim(state)
    key = (
        await cloud_link_service.exchange(pending, code) if pending and code and not error else None
    )
    if key is None:
        return RedirectResponse(cloud_link_service.result_url(cloud_link_service.FAILED))
    await anyio.to_thread.run_sync(cloud_link_service.store_key, db, pending, key)
    logger.info("Organization %s linked to Rhesis cloud", pending["organization_id"])
    return RedirectResponse(cloud_link_service.result_url(cloud_link_service.LINKED))


@router.delete(
    "/rhesis-key", response_model=PlatformKeyStatus, **capability(Permission.Platform.MANAGE)
)
def delete_rhesis_key(
    db: Session = Depends(get_db_session),
    current_user: User = Depends(require_current_user_or_token),
) -> PlatformKeyStatus:
    """Clear the org's stored platform key and return the resulting status.

    Clearing the DB-stored key does not guarantee ``configured=False``: a
    process-wide ``RHESIS_API_KEY`` env var, if set, remains the effective
    key. Returning the real status (instead of a hardcoded dict) keeps this
    consistent with ``set_rhesis_key`` and reflects that fallback correctly.
    """
    status = platform_key_service.clear_platform_api_key(db, current_user.organization_id)
    return PlatformKeyStatus(**status)
