"""Which group of work a call belongs to, without the caller naming one.

The rhesis CLI and the `rhesis mcp` proxy send the checkout, git branch and remote on every
call (``WORK_HEADERS``). From them Rhesis finds the project (by remote, then name, else it
makes one) and, on a write, opens or joins the caller's group for that checkout and branch.
A call with no context (the hosted MCP server, used by the Claude Code plugin) joins the
caller's current group: the one their last call with context touched.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Mapping, Optional

import anyio
from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.rbac import authorize, denial
from rhesis.backend.app.constants import (
    CURRENT_WORK_HOURS,
    WORK_BRANCH_HEADER,
    WORK_CHECKOUT_HEADER,
    WORK_REMOTE_HEADER,
    WORK_REPO_NAME_HEADER,
    DevSessionError,
)
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.enforcement import enforce_quota
from rhesis.backend.app.services.dev_session import service
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.app.services.dev_session.repo import (
    CHECKOUT_ID_KEY,
    create_repo_project,
    link_repo,
    match_repo_project,
    repo_record,
)
from rhesis.environments import is_checkout_id

#: Request state: the call's checkout id, its work context, and whether it made the project.
STATE_CHECKOUT = "work_checkout_id"
STATE_CONTEXT = "work_context"
STATE_PROJECT_CREATED = "work_project_created"
#: Request state the tenant session reads to record new rows under the group.
STATE_GROUP = "dev_session_id"

_BRANCH_LENGTH = 200
_NAME_LENGTH = 200
_CURRENT_KEY = "dev:current:"
_WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})
#: The MCP endpoint's own requests carry the headers only to forward them to the tools.
_MCP_PATH = "/mcp"


@dataclass(frozen=True)
class RepoContext:
    checkout_id: Optional[str]
    branch: str
    remote_url: Optional[str]
    name: str


def _clean(value: Optional[str], limit: int) -> Optional[str]:
    value = (value or "").strip()
    return value[:limit] or None


def repo_context(headers: Mapping[str, str]) -> Optional[RepoContext]:
    """The call's checkout context, or None when it sends none."""
    checkout = _clean(headers.get(WORK_CHECKOUT_HEADER), 32)
    branch = _clean(headers.get(WORK_BRANCH_HEADER), _BRANCH_LENGTH)
    if not checkout and not branch:
        return None
    remote = _clean(headers.get(WORK_REMOTE_HEADER), 2048)
    name = _clean(headers.get(WORK_REPO_NAME_HEADER), _NAME_LENGTH) or "repository"
    return RepoContext(
        checkout_id=checkout if is_checkout_id(checkout) else None,
        branch=branch or "main",
        remote_url=remote,
        name=name,
    )


def applies_to(request: Request) -> bool:
    return not request.url.path.startswith(_MCP_PATH)


def opens_group(request: Request) -> bool:
    """Writes open or join a group; reads only find the project."""
    return request.method in _WRITES


# --- The project -------------------------------------------------------------------------


def _not_accessible(project: Project, reason: str) -> DevSessionProblem:
    return DevSessionProblem(
        403,
        DevSessionError.PROJECT_NOT_ACCESSIBLE,
        f"Project {project.name!r} matches this repository, but this call cannot open it: "
        f"{reason}.",
        "Ask a project owner to add you, or set the project with `rhesis init --project <id>`.",
        extra={"project_id": str(project.id)},
    )


def _new_project(request: Request, db: Session, repo: dict, user: User) -> Project:
    """Made the way POST /projects/ makes one: project:create, then the quota."""
    organization = db.get(Organization, user.organization_id)
    principal = resolve_principal_from_request(user, request)
    if not authorize(principal, Permission.Project.CREATE, project_id=None, db=db):
        raise denial(Permission.Project.CREATE, request, user, "Not allowed to create a project")
    enforce_quota(db, str(organization.id), organization, QuotaResource.PROJECTS)
    return create_repo_project(db, repo, organization, user)


def _project_for(
    request: Request, db: Session, user: User, repo: dict, project_id: Optional[str]
) -> tuple[Project, bool]:
    """The repository's project and whether this call made it."""
    from rhesis.backend.app.dependencies import assert_project_access

    if project_id:
        assert_project_access(request, user, project_id, db)
        project = project_crud.find_project(db, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return project, False
    project = match_repo_project(db, repo)
    if project is None:
        return _new_project(request, db, repo, user), True
    try:
        assert_project_access(request, user, str(project.id), db)
    except HTTPException as error:
        if error.status_code == 403:
            raise _not_accessible(project, str(error.detail)) from error
        raise
    link_repo(db, project, repo)
    return project, False


# --- The group ---------------------------------------------------------------------------


def _remember_current(user_id: str, group: DevSession) -> None:
    """Point the caller's context-free calls (the hosted MCP server) at this group."""
    from rhesis.backend.app.services.connector.redis_client import redis_manager

    async def _set() -> None:
        if not redis_manager.is_available:
            return
        value = json.dumps({"id": str(group.id), "project_id": str(group.project_id)})
        await redis_manager.client.set(
            f"{_CURRENT_KEY}{user_id}", value, ex=CURRENT_WORK_HOURS * 3600
        )

    try:
        anyio.from_thread.run(_set)
    except Exception:  # Not in a worker thread, or Redis is down: the fallback just misses.
        pass


async def current_group_id(user_id: str) -> Optional[str]:
    """The group the caller's last call with context touched, if within the window."""
    from rhesis.backend.app.services.connector.redis_client import redis_manager

    if not redis_manager.is_available:
        return None
    try:
        raw = await redis_manager.client.get(f"{_CURRENT_KEY}{user_id}")
    except Exception:
        return None
    if not raw:
        return None
    try:
        return str(uuid.UUID(json.loads(raw)["id"]))
    except (ValueError, KeyError, TypeError):
        return None


def join_group(
    db: Session, user: User, project: Project, context: RepoContext, title: Optional[str] = None
) -> DevSession:
    """Open or join the caller's group for this checkout and branch, and make it current."""
    org_id, user_id = str(user.organization_id), str(user.id)
    repo = {**repo_record(context.name, context.remote_url), CHECKOUT_ID_KEY: context.checkout_id}
    with temporary_project_scope(db, org_id, user_id, str(project.id)):
        group = service.open_or_join(
            db, user_id=user_id, project=project, repo=repo, branch=context.branch, title=title
        )
        db.commit()
    _remember_current(user_id, group)
    return group


def resolve(
    request: Request, user: User, context: RepoContext, project_id: Optional[str], db: Session
) -> str:
    """The call's project; on a write, also its group, recorded on the request."""
    repo = repo_record(context.name, context.remote_url)
    project, created = _project_for(request, db, user, repo, project_id)
    setattr(request.state, STATE_CHECKOUT, context.checkout_id)
    setattr(request.state, STATE_CONTEXT, context)
    setattr(request.state, STATE_PROJECT_CREATED, created)
    if created:
        db.commit()
    if opens_group(request):
        group = join_group(db, user, project, context)
        setattr(request.state, STATE_GROUP, str(group.id))
    return str(project.id)
