"""The project a repository belongs to: matched by its remote, then by name, else made."""

from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import DevWorkError
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem
from rhesis.backend.app.services.project import create_member_project
from rhesis.dev_cycle import normalise_remote, remote_without_credentials
from rhesis.environments import checkout_environment

#: Key in a work's ``repo`` record; the project's record never has it.
CHECKOUT_ID_KEY = "checkout_id"


def repo_record(name: str, remote_url: Optional[str]) -> dict:
    """What a work and its project store about the repository, never with credentials.
    With a remote, the name is the remote's repository name: the checkout's folder may be
    called anything (``repo``, ``app``, a worktree name)."""
    key = normalise_remote(remote_url)
    return {
        "name": key.rsplit("/", 1)[-1] if key else name,
        "key": key,
        "remote_url": remote_without_credentials(remote_url.strip()) if key else None,
    }


def work_environment(work: models.DevWork) -> str:
    """Where the work's agent registers: ``local-<checkout id>`` for the checkout that
    started it, so another checkout of the same repo never answers its runs."""
    return checkout_environment((work.repo or {}).get(CHECKOUT_ID_KEY))


def _repo_key(project: models.Project) -> Optional[str]:
    return ((project.attributes or {}).get("repo") or {}).get("key")


def match_repo_project(db: Session, repo: dict) -> Optional[models.Project]:
    """The project for *repo*: by key, else the one project with its name that is not
    linked to another repository (any, when the repo has no remote). ``None`` when nothing
    matches."""
    by_key, by_name = project_crud.find_projects_for_repo(db, key=repo["key"], name=repo["name"])
    if by_key:
        return by_key[0]
    unlinked = [p for p in by_name if not repo["key"] or not _repo_key(p)]
    if len(unlinked) > 1:
        raise _ambiguous(repo["name"], unlinked)
    return unlinked[0] if unlinked else None


def needs_link(project: models.Project, repo: dict) -> bool:
    """A project matched by name, not yet linked to a repository with a remote."""
    return bool(repo["key"]) and not _repo_key(project)


def link_repo(db: Session, project: models.Project, repo: dict) -> None:
    """The project learns the repository's key, so the next match is by key."""
    project_crud.set_project_repo(db, project, repo)


def create_repo_project(
    db: Session, repo: dict, organization: Organization, user: User
) -> models.Project:
    """A new project named after the repository, made the way ``POST /projects/`` makes one.
    The caller checks ``project:create`` and the quota first."""
    project = schemas.ProjectCreate(name=repo["name"], attributes={"repo": repo})
    return create_member_project(db, project, organization, user)


def _ambiguous(name: str, projects: list[models.Project]) -> DevWorkProblem:
    return DevWorkProblem(
        409,
        DevWorkError.AMBIGUOUS_PROJECT,
        f"{len(projects)} projects are named {name!r} and none is linked to this repository.",
        "Pass project_id with the id of the project to use.",
        extra={"candidates": [{"id": str(p.id), "name": p.name} for p in projects]},
    )
