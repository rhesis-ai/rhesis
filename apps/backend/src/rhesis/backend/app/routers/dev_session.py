"""Dev sessions: a coding agent's work for one request, and the page that shows it.

The routes with a session id find the session's project themselves (``locate_session``)
and work inside it, so they answer whatever project the request is scoped to, and for a
session that has ended.
"""

import uuid
from contextlib import contextmanager
from typing import Iterator, List, Optional

from fastapi import Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.rbac import (
    authorize,
    authorize_object,
    denial,
    project_id_from_scope,
    require_object,
)
from rhesis.backend.app.auth.user_utils import (
    is_interactive_request,
    require_current_user_or_token,
    require_interactive_user,
)
from rhesis.backend.app.constants import (
    DEV_SESSION_RESOURCE_NAME,
    DEV_SESSION_ROUTE_PREFIX,
    DEV_SESSION_TAG,
    DevSessionError,
    DevSessionStatus,
)
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.dependencies import (
    assert_project_access,
    get_current_organization,
    get_tenant_db_session,
)
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.enforcement import enforce_quota
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.dev_run import RunAgentRequest
from rhesis.backend.app.schemas.dev_session import (
    ApprovalModeChange,
    DevSessionApproval,
    DevSessionDetail,
    DevSessionEventCreate,
    DevSessionEventCreated,
    DevSessionPage,
    DevSessionRead,
    DevSessionStart,
    DevSessionStarted,
    DevSessionUpdate,
    DevSessionUpdated,
)
from rhesis.backend.app.services.dev_run import start
from rhesis.backend.app.services.dev_session import approval, service
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.app.services.dev_session.page import session_page
from rhesis.backend.app.services.dev_session.repo import (
    CHECKOUT_ID_KEY,
    create_repo_project,
    link_repo,
    match_repo_project,
    repo_record,
    session_environment,
)
from rhesis.backend.app.services.dev_session.scope import locate_session
from rhesis.backend.app.services.instance_readiness import instance_readiness
from rhesis.backend.app.utils.execution_validation import handle_execution_error

router = RhesisRouter(
    prefix=DEV_SESSION_ROUTE_PREFIX,
    tags=[DEV_SESSION_TAG],
    responses={404: {"description": "Not found"}},
    dependencies=[Depends(require_current_user_or_token)],
    resource=DEV_SESSION_RESOURCE_NAME,
)


def _not_accessible(project: Project, reason: str) -> DevSessionProblem:
    return DevSessionProblem(
        403,
        DevSessionError.PROJECT_NOT_ACCESSIBLE,
        f"Project {project.name!r} matches this repository, but this call cannot open it: "
        f"{reason}.",
        "Ask a project owner to add you, or pass project_id of a project you belong to.",
        extra={"project_id": str(project.id)},
    )


def _require_access(request: Request, user: User, db: Session, project: Project) -> None:
    try:
        assert_project_access(request, user, str(project.id), db)
    except HTTPException as error:
        if error.status_code == 403:
            raise _not_accessible(project, str(error.detail)) from error
        raise


def _new_project(
    request: Request, db: Session, repo: dict, organization: Organization, user: User
) -> Project:
    """Made the way POST /projects/ makes one: project:create, then the quota."""
    principal = resolve_principal_from_request(user, request)
    if not authorize(principal, Permission.Project.CREATE, project_id=None, db=db):
        raise denial(Permission.Project.CREATE, request, user, "Not allowed to create a project")
    enforce_quota(db, str(organization.id), organization, QuotaResource.PROJECTS)
    return create_repo_project(db, repo, organization, user)


def _project_for(
    request: Request,
    db: Session,
    payload: DevSessionStart,
    repo: dict,
    organization: Organization,
    user: User,
) -> tuple[Project, bool]:
    """The session's project and whether it was made for it."""
    if payload.project_id is not None:
        assert_project_access(request, user, str(payload.project_id), db)
        project = project_crud.find_project(db, str(payload.project_id))
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return project, False
    project = match_repo_project(db, repo)
    if project is None:
        return _new_project(request, db, repo, organization, user), True
    _require_access(request, user, db, project)
    link_repo(db, project, repo)
    return project, False


@router.post("/", response_model=DevSessionStarted)
def start_dev_session(
    payload: DevSessionStart,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    organization: Organization = Depends(get_current_organization),
    current_user: User = Depends(require_current_user_or_token),
):
    """Start a session for a request, in the project of the repository it is about."""
    repo = repo_record(payload.repo.name, payload.repo.remote_url)
    org_id, user_id = str(organization.id), str(current_user.id)
    try:
        project, created = _project_for(request, db, payload, repo, organization, current_user)
    except DevSessionProblem as problem:
        raise problem.http() from problem
    session_repo = {**repo, CHECKOUT_ID_KEY: payload.repo.checkout_id}
    with temporary_project_scope(db, org_id, user_id, str(project.id)):
        session = service.start_session(
            db, payload, repo=session_repo, project=project, user_id=user_id
        )
    return DevSessionStarted(
        session_id=session.id,
        url=service.session_url(session.id),
        project={"id": project.id, "name": project.name, "created": created},
        instance=instance_readiness(db, current_user),
        budget_usd=session.budget_usd,
        approval_mode=session.approval_mode,
        environment=session_environment(session),
    )


@router.get("/", response_model=List[DevSessionRead])
def list_dev_sessions(
    response: Response,
    status: Optional[DevSessionStatus] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_tenant_db_session),
):
    """The project's sessions, newest first."""
    rows, total = dev_session_crud.list_dev_sessions(
        db, status=status.value if status else None, skip=skip, limit=limit
    )
    response.headers["X-Total-Count"] = str(total)
    return rows


@contextmanager
def _in_session_project(
    request: Request, db: Session, user: User, session_id: uuid.UUID, permission: Permission
) -> Iterator[DevSession]:
    """The session, with *db* scoped to its project for the block."""
    org_id, user_id = str(user.organization_id), str(user.id)
    try:
        session = locate_session(db, org_id, user_id, session_id)
    except DevSessionProblem as problem:
        raise problem.http() from problem
    # Refuses a token bound to another project.
    assert_project_access(request, user, str(session.project_id), db)
    principal = resolve_principal_from_request(user, request)
    if not authorize(principal, permission, project_id=session.project_id, db=db):
        raise denial(permission, request, user, "Not authorized for this session")
    with temporary_project_scope(db, org_id, user_id, str(session.project_id)):
        yield session


def _require_own(request: Request, db: Session, user: User, session: DevSession) -> None:
    require_object(
        request,
        user,
        Permission.DevSession.UPDATE_OWN,
        session,
        db=db,
        detail="Only the person the session works for can change it",
    )


def _developer_decides(request: Request, db: Session, user: User, session: DevSession) -> bool:
    """What the approval and approval-mode routes require, so the page shows their buttons
    only to who may use them: the owner, signed in to the app, allowed to update."""
    if not is_interactive_request(request):
        return False
    principal = resolve_principal_from_request(user, request)
    return authorize(
        principal, Permission.DevSession.UPDATE, project_id=session.project_id, db=db
    ) and authorize_object(
        principal,
        Permission.DevSession.UPDATE_OWN,
        session,
        project_id=project_id_from_scope(db),
        db=db,
    )


@contextmanager
def _as_developer(
    request: Request, db: Session, user: User, session_id: uuid.UUID
) -> Iterator[DevSession]:
    """The session, for a decision only its developer makes in the browser."""
    with _in_session_project(
        request, db, user, session_id, Permission.DevSession.UPDATE
    ) as session:
        _require_own(request, db, user, session)
        try:
            yield session
        except DevSessionProblem as problem:
            raise problem.http() from problem


@router.get("/{session_id}", response_model=DevSessionDetail)
def read_dev_session(
    session_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """The session for the agent: header, plan, the last 20 events, item counts."""
    with _in_session_project(
        request, db, current_user, session_id, Permission.DevSession.READ
    ) as session:
        return DevSessionDetail.model_validate(service.session_detail(db, session))


@router.get("/{session_id}/page", response_model=DevSessionPage)
def read_dev_session_page(
    session_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """The session for its page: plan, every run with its failure groups, comparisons,
    code changes and everything it made."""
    with _in_session_project(
        request, db, current_user, session_id, Permission.DevSession.READ
    ) as session:
        decides = _developer_decides(request, db, current_user, session)
        page = session_page(db, session, can_decide=decides)
        return DevSessionPage.model_validate(page)


@router.patch("/{session_id}", response_model=DevSessionUpdated)
def update_dev_session(
    session_id: uuid.UUID,
    payload: DevSessionUpdate,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """Change the plan, budget or title, or keep or discard the session."""
    with _in_session_project(
        request, db, current_user, session_id, Permission.DevSession.UPDATE
    ) as session:
        _require_own(request, db, current_user, session)
        try:
            service.update_session(
                db, session, payload, str(current_user.organization_id), str(current_user.id)
            )
        except DevSessionProblem as problem:
            raise problem.http() from problem
        updated = DevSessionUpdated.model_validate(session)
        if payload.approved and not approval.is_approved(db, session):
            updated.approval = approval.waiting_for_developer(session)
        return updated


@router.post("/{session_id}/approval", response_model=DevSessionUpdated)
def approve_dev_session(
    session_id: uuid.UUID,
    payload: DevSessionApproval,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_interactive_user),
):
    """The developer approves the plan and budget the page showed them; 409 when either
    changed since. Only a person signed in to the app can: API keys, app (OAuth) tokens and
    delegated tokens are refused with 403, so a coding agent can never approve its own plan."""
    with _as_developer(request, db, current_user, session_id) as session:
        approval.approve_in_browser(db, session, payload.budget_usd, payload.plan_fingerprint)
        return DevSessionUpdated.model_validate(session)


@router.put("/{session_id}/approval_mode", response_model=DevSessionUpdated)
def change_approval_mode(
    session_id: uuid.UUID,
    payload: ApprovalModeChange,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_interactive_user),
):
    """The developer picks when they approve: the plan once, each create, or each run.
    Refused like the approval for anything but a person signed in to the app."""
    with _as_developer(request, db, current_user, session_id) as session:
        approval.set_approval_mode(db, session, payload.approval_mode)
        return DevSessionUpdated.model_validate(session)


@router.post("/{session_id}/runs", **capability(Permission.TestRun.EXECUTE))
def run_agent(
    session_id: uuid.UUID,
    payload: RunAgentRequest,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """Run a test set on the developer's local agent, tagged local, with repeats. With
    dry_run, only the cost and time estimate. Refused over the session's budget."""
    with _in_session_project(
        request, db, current_user, session_id, Permission.DevSession.UPDATE
    ) as session:
        _require_own(request, db, current_user, session)
        try:
            return start.run_agent(db, current_user, session, payload)
        except DevSessionProblem as problem:
            raise problem.http() from problem
        except HTTPException:
            raise
        except Exception as error:
            raise handle_execution_error(error, operation="run the agent") from error


@router.post(
    "/{session_id}/events",
    response_model=DevSessionEventCreated,
    **capability(Permission.DevSession.UPDATE),
)
def log_dev_session_event(
    session_id: uuid.UUID,
    payload: DevSessionEventCreate,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """Add a timeline entry: what the agent read, changed, noted or had approved."""
    with _in_session_project(
        request, db, current_user, session_id, Permission.DevSession.UPDATE
    ) as session:
        _require_own(request, db, current_user, session)
        try:
            event = service.log_event(db, session, payload.kind, payload.data)
        except DevSessionProblem as problem:
            raise problem.http() from problem
        return DevSessionEventCreated(event_id=event.id)
