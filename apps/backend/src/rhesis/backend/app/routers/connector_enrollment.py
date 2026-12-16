"""Connecting a local agent: one-use codes for its key (``connect_agent``) and the check
that it is connected (``check_agent``)."""

from __future__ import annotations

import uuid
from functools import partial
from typing import Optional

import anyio
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from rhesis.backend.app import dependencies
from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.used_token_store import TokenStoreUnavailableError
from rhesis.backend.app.auth.user_utils import require_current_user_or_token, revoking_grant
from rhesis.backend.app.constants import DEV_SESSION_HEADER
from rhesis.backend.app.dependencies import (
    OffLoopSession,
    get_off_loop_db_session,
    get_off_loop_tenant_session,
    get_project_context,
)
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.services import oauth_server
from rhesis.backend.app.services.connector import enrollment
from rhesis.backend.app.services.connector.manager import connection_manager
from rhesis.backend.app.services.dev_run import check
from rhesis.backend.app.services.dev_run.code_version import read_agent
from rhesis.backend.app.services.dev_run.guidance import (
    AgentRuntime,
    bridge_guidance,
    otlp_guidance,
)
from rhesis.backend.app.services.dev_session.context import STATE_CHECKOUT
from rhesis.backend.app.services.dev_session.repo import session_environment
from rhesis.backend.app.utils.rate_limit import ENROLLMENT_REDEEM_LIMIT, limiter
from rhesis.environments import Environment, checkout_environment, is_valid_environment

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
    # Only for an agent not written in Python: exporter settings and the bridge file.
    otlp: Optional[dict] = None
    bridge: Optional[dict] = None


class RedeemRequest(BaseModel):
    code: str = Field(..., max_length=32)


def _load_project(db, project_id: str) -> Optional[Project]:
    return db.query(Project).filter(Project.id == project_id).first()


def _session_environment(request: Request, user: User, project_id: str) -> str:
    """The call's checkout environment, ``local-<id>``: from its checkout header, else from
    the group it joined (the hosted MCP server's calls)."""
    checkout = getattr(request.state, STATE_CHECKOUT, None)
    if checkout:
        return checkout_environment(checkout)
    header = request.headers.get(DEV_SESSION_HEADER)
    try:
        session_id = uuid.UUID(header) if header else None
    except ValueError:
        session_id = None
    if session_id is None:
        return Environment.LOCAL.value
    org_id, user_id = str(user.organization_id), str(user.id)
    with dependencies.get_db_with_tenant_variables(org_id, user_id, project_id) as db:
        session = db.get(DevSession, session_id)
        return session_environment(session) if session else Environment.LOCAL.value


@router.post(
    "/enrollments",
    response_model=EnrollmentCreated,
    response_model_exclude_none=True,
    **capability(Permission.Token.CREATE),
)
async def create_enrollment(
    request: Request,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
    runtime: AgentRuntime = Query(AgentRuntime.PYTHON),
):
    """A code that `rhesis connect` trades for this project's agent key, once, within 10 minutes.

    With ``runtime=other`` the answer also carries the OTLP settings and the bridge file.
    """
    project = await anyio.to_thread.run_sync(_load_project, db, project_id) if project_id else None
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "no_project",
                "message": "Connecting an agent needs a project.",
                "fix": "Run `rhesis init --show` in the agent's repository, then call again.",
            },
        )
    scopes = enrollment.token_scopes(resolve_principal_from_request(current_user, request))
    try:
        created = await enrollment.create(current_user, project, scopes, revoking_grant(request))
    except TokenStoreUnavailableError:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=_UNAVAILABLE)
    if runtime == AgentRuntime.PYTHON:
        return EnrollmentCreated(
            code=created.code,
            expires_in_s=created.expires_in_s,
            command=created.command,
            env=list(enrollment.ENV_KEYS),
        )
    base_url = oauth_server.issuer_for(request.url.scheme, request.url.netloc)
    base_url = base_url or f"{request.url.scheme}://{request.url.netloc}"
    environment = await anyio.to_thread.run_sync(
        _session_environment, request, current_user, str(project.id)
    )
    otlp = otlp_guidance(base_url, environment)
    return EnrollmentCreated(
        code=created.code,
        expires_in_s=created.expires_in_s,
        command=f"{created.command} --otlp",
        env=[*enrollment.ENV_KEYS, *otlp["env"]],
        otlp=otlp,
        bridge=bridge_guidance(),
    )


@router.get("/check", **capability(Permission.Endpoint.READ))
async def check_agent(
    request: Request,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
    function: Optional[str] = Query(None, max_length=255),
    environment: Optional[str] = Query(
        None, max_length=64, description="Default: this checkout's environment"
    ),
):
    """Whether the developer's agent is connected, its functions, whether traces arrive,
    the code it runs, whether models are ready, and the fix for each problem."""
    project = await anyio.to_thread.run_sync(_load_project, db, project_id) if project_id else None
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "no_project",
                "message": "Checking an agent needs a project.",
                "fix": "Run `rhesis init --show` in the agent's repository, then call again.",
            },
        )
    if environment is not None and not is_valid_environment(environment):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "unknown_environment",
                "message": f"Unknown environment {environment[:40]!r}.",
                "fix": "Leave environment out: this checkout's environment is used.",
            },
        )
    env = environment or await anyio.to_thread.run_sync(
        _session_environment, request, current_user, str(project.id)
    )
    statuses = await connection_manager.environment_statuses(str(project.id), [env])
    served, _ = await connection_manager.served_names(str(project.id), env)
    agent = await read_agent(str(project.id), env)
    return await anyio.to_thread.run_sync(
        partial(
            check.check_agent,
            db,
            current_user,
            project,
            env,
            connected=bool(statuses and statuses[0].connected),
            served=set(served),
            agent=agent,
            function=function,
        )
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
