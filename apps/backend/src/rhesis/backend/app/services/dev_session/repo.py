"""The project a repository belongs to: matched by its remote, then by name, else made."""

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import DevSessionError
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.app.services.project import create_member_project
from rhesis.environments import checkout_environment

#: Key in a session's ``repo`` record; the project's record never has it.
CHECKOUT_ID_KEY = "checkout_id"

# git@host:org/repo, with no scheme.
_SCP_LIKE = re.compile(r"^(?:[^@/]+@)?(?P<host>[^:/]+):(?P<path>.+)$")


@dataclass(frozen=True)
class RepoProject:
    project: models.Project
    created: bool


def normalise_remote(remote_url: Optional[str]) -> Optional[str]:
    """``host/org/repo`` for a git remote, or ``None`` when it names no remote host.

    User info (and so any credentials), port, query, a trailing ``.git`` and slashes are
    dropped and the host is lowercased; the path keeps its case.
    """
    url = (remote_url or "").strip()
    if not url:
        return None
    if "://" in url:
        parts = urlsplit(url)
        host, path = parts.hostname, parts.path
    else:
        match = _SCP_LIKE.match(url)
        if match is None:
            return None
        host, path = match.group("host"), match.group("path")
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")].rstrip("/")
    if not host or not path:
        return None
    return f"{host.lower()}/{path}"


def _without_credentials(remote_url: str) -> str:
    """*remote_url* without user info, query or fragment. The scp-like form has no password
    field, so it stays as given."""
    if "://" not in remote_url:
        return remote_url
    parts = urlsplit(remote_url)
    netloc = parts.hostname or ""
    if parts.port:
        netloc = f"{netloc}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def repo_record(name: str, remote_url: Optional[str]) -> dict:
    """What a session and its project store about the repository, never with credentials."""
    key = normalise_remote(remote_url)
    return {
        "name": name,
        "key": key,
        "remote_url": _without_credentials(remote_url.strip()) if key else None,
    }


def session_environment(session: models.DevSession) -> str:
    """Where the session's agent registers: ``local-<checkout id>`` for the checkout that
    started it, so another checkout of the same repo never answers its runs."""
    return checkout_environment((session.repo or {}).get(CHECKOUT_ID_KEY))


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


def link_repo(db: Session, project: models.Project, repo: dict) -> None:
    """A project matched by name learns the repository's key, so the next match is by key."""
    if repo["key"] and not _repo_key(project):
        project_crud.set_project_repo(db, project, repo)


def create_repo_project(
    db: Session, repo: dict, organization: Organization, user: User
) -> models.Project:
    """A new project named after the repository, made the way ``POST /projects/`` makes one.
    The caller checks ``project:create`` and the quota first."""
    project = schemas.ProjectCreate(name=repo["name"], attributes={"repo": repo})
    return create_member_project(db, project, organization, user)


def _ambiguous(name: str, projects: list[models.Project]) -> DevSessionProblem:
    return DevSessionProblem(
        409,
        DevSessionError.AMBIGUOUS_PROJECT,
        f"{len(projects)} projects are named {name!r} and none is linked to this repository.",
        "Pass project_id with the id of the project to use.",
        extra={"candidates": [{"id": str(p.id), "name": p.name} for p in projects]},
    )
