"""Which group of work a call belongs to, without the caller naming one.

The rhesis CLI sends the checkout, git branch and remote on every call (``WORK_HEADERS``).
From them Rhesis finds the project (by remote, then name, else it makes one) and, on a write,
opens or joins the caller's group for that checkout and branch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.rbac import authorize, denial
from rhesis.backend.app.constants import (
    DevWorkError,
)
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.models.dev_work import DevWork
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.enforcement import enforce_quota
from rhesis.backend.app.services.dev_work import service
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem
from rhesis.backend.app.services.dev_work.repo import (
    CHECKOUT_ID_KEY,
    create_repo_project,
    link_repo,
    match_repo_project,
    needs_link,
    repo_record,
)
from rhesis.dev_cycle import BRANCH_HEADER, CHECKOUT_HEADER, REMOTE_HEADER, REPO_NAME_HEADER
from rhesis.environments import is_checkout_id

#: Request state: the call's checkout id.
STATE_CHECKOUT = "work_checkout_id"
#: Request state the tenant session reads to record new rows under the group.
STATE_GROUP = "dev_work_id"

_BRANCH_LENGTH = 200
_NAME_LENGTH = 200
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
    checkout = _clean(headers.get(CHECKOUT_HEADER), 32)
    branch = _clean(headers.get(BRANCH_HEADER), _BRANCH_LENGTH)
    if not checkout and not branch:
        return None
    remote = _clean(headers.get(REMOTE_HEADER), 2048)
    name = _clean(headers.get(REPO_NAME_HEADER), _NAME_LENGTH) or "repository"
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


def _not_accessible(project: Project, reason: str) -> DevWorkProblem:
    return DevWorkProblem(
        403,
        DevWorkError.PROJECT_NOT_ACCESSIBLE,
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
) -> tuple[Optional[Project], bool]:
    """The repository's project and whether this call made it. Only a write makes one or
    links one found by name; a read with no match has no project."""
    from rhesis.backend.app.dependencies import assert_project_access

    if project_id:
        assert_project_access(request, user, project_id, db)
        project = project_crud.find_project(db, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return project, False
    write = opens_group(request)
    project = match_repo_project(db, repo)
    if project is None:
        return (_new_project(request, db, repo, user), True) if write else (None, False)
    try:
        assert_project_access(request, user, str(project.id), db)
    except HTTPException as error:
        if error.status_code == 403:
            raise _not_accessible(project, str(error.detail)) from error
        raise
    # Without project:update the project still matches by name; it just isn't linked.
    if write and needs_link(project, repo) and _may_update(request, db, user, project):
        link_repo(db, project, repo)
    return project, False


def _may_update(request: Request, db: Session, user: User, project: Project) -> bool:
    principal = resolve_principal_from_request(user, request)
    return authorize(principal, Permission.Project.UPDATE, project_id=project.id, db=db)


# --- The group ---------------------------------------------------------------------------


def join_group(db: Session, user: User, project: Project, context: RepoContext) -> DevWork:
    """Open or join the caller's group for this checkout and branch."""
    org_id, user_id = str(user.organization_id), str(user.id)
    repo = {**repo_record(context.name, context.remote_url), CHECKOUT_ID_KEY: context.checkout_id}
    with temporary_project_scope(db, org_id, user_id, str(project.id)):
        group = service.open_or_join(
            db, user_id=user_id, project=project, repo=repo, branch=context.branch
        )
        db.commit()
    return group


def resolve(
    request: Request, user: User, context: RepoContext, project_id: Optional[str], db: Session
) -> Optional[str]:
    """The call's project; on a write, also its group, recorded on the request. None for a
    read from a repository with no project yet."""
    repo = repo_record(context.name, context.remote_url)
    project, created = _project_for(request, db, user, repo, project_id)
    setattr(request.state, STATE_CHECKOUT, context.checkout_id)
    if project is None:
        return None
    if created:
        db.commit()
    if opens_group(request):
        group = join_group(db, user, project, context)
        setattr(request.state, STATE_GROUP, str(group.id))
    return str(project.id)
