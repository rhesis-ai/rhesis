"""One-use codes that connect a local agent process to its project (``connect_agent``)."""

from __future__ import annotations

from functools import partial
from typing import Optional

import anyio
from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.used_token_store import TokenStoreUnavailableError
from rhesis.backend.app.auth.user_utils import oauth_grant_of, require_current_user_or_token
from rhesis.backend.app.dependencies import (
    OffLoopSession,
    get_off_loop_db_session,
    get_off_loop_tenant_session,
    get_project_context,
)
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.services import oauth_server
from rhesis.backend.app.services.connector import enrollment
from rhesis.backend.app.utils.rate_limit import ENROLLMENT_REDEEM_LIMIT, limiter

router = RhesisRouter(prefix="/connector", tags=["connector"], resource="connector")

_UNAVAILABLE = {
    "code": "temporarily_unavailable",
    "message": "Connecting agents is unavailable right now.",
    "fix": "Try again in a minute.",
}


class EnrollmentCreated(BaseModel):
    code: str
    expires_in_s: int
    command: str
    env: list[str]


class RedeemRequest(BaseModel):
    code: str = Field(..., max_length=32)


def _load_project(db, project_id: str) -> Optional[Project]:
    return db.query(Project).filter(Project.id == project_id).first()


@router.post(
    "/enrollments",
    response_model=EnrollmentCreated,
    **capability(Permission.Token.CREATE),
)
async def create_enrollment(
    request: Request,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """A code that `rhesis connect` trades for this project's agent key, once, within 10 minutes."""
    project = await anyio.to_thread.run_sync(_load_project, db, project_id) if project_id else None
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "no_project",
                "message": "Connecting an agent needs a project.",
                "fix": "Pass session_id from start_session.",
            },
        )
    scopes = enrollment.token_scopes(resolve_principal_from_request(current_user, request))
    try:
        created = await enrollment.create(current_user, project, scopes, oauth_grant_of(request))
    except TokenStoreUnavailableError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE)
    return EnrollmentCreated(
        code=created.code,
        expires_in_s=created.expires_in_s,
        command=created.command,
        env=list(enrollment.ENV_KEYS),
    )


@router.post("/enrollments/redeem", include_in_schema=False)
@limiter.limit(ENROLLMENT_REDEEM_LIMIT)
async def redeem_enrollment(
    request: Request,
    body: RedeemRequest,
    db: OffLoopSession = Depends(get_off_loop_db_session),
):
    """Public: the one-use code is the credential. The key is in this answer and nowhere else."""
    base_url = oauth_server.issuer_for(request.url.scheme, request.url.netloc)
    try:
        payload = await enrollment.claim(body.code)
        result = await anyio.to_thread.run_sync(partial(enrollment.mint_agent_key, db, payload))
    except enrollment.EnrollmentError as e:
        return JSONResponse({"detail": e.detail}, status_code=status.HTTP_410_GONE)
    except TokenStoreUnavailableError:
        return JSONResponse({"detail": _UNAVAILABLE}, status_code=503)
    result["base_url"] = base_url or f"{request.url.scheme}://{request.url.netloc}"
    return JSONResponse(result, headers={"Cache-Control": "no-store"})
