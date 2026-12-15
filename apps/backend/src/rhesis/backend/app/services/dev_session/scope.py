"""From a session id to the project it belongs to.

A session row sits under ``project_isolation``, so it is invisible until the request is
scoped to its project, and the project is what we are looking for. So the session is
probed for in each project the caller belongs to, as ``/resolve`` does, and the answer is
cached: a session never changes project.
"""

import threading
import uuid
from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DEV_SESSION_INFO_KEY, DevSessionStatus
from rhesis.backend.app.crud.dev_session import get_dev_session
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.services.dev_session.approval import forget_request_approvals
from rhesis.backend.app.services.dev_session.errors import (
    not_session_owner,
    session_ended,
    session_not_found,
)
from rhesis.backend.app.services.project_membership import list_other_member_projects

_CACHE_LIMIT = 10_000
_project_of_session: dict[str, tuple[str, str]] = {}
_cache_lock = threading.Lock()


def _remember(session_id: str, organization_id: str, project_id: str) -> None:
    with _cache_lock:
        if len(_project_of_session) >= _CACHE_LIMIT:
            _project_of_session.clear()
        _project_of_session[session_id] = (organization_id, project_id)


def _cached_project(session_id: str, organization_id: str) -> Optional[str]:
    cached = _project_of_session.get(session_id)
    if cached is None or cached[0] != organization_id:
        return None
    return cached[1]


def load_in_project(
    db: Session, organization_id: str, user_id: str, project_id: str, session_id: uuid.UUID
) -> Optional[DevSession]:
    with temporary_project_scope(db, organization_id, user_id, project_id):
        return get_dev_session(db, session_id)


def locate_session(
    db: Session, organization_id: str, user_id: str, session_id: uuid.UUID
) -> DevSession:
    """The session, if it is in a project the caller belongs to. Raises a 404 problem, the
    same for a session in a project they don't belong to as for one that doesn't exist."""
    key = str(session_id)
    projects = [p for p, _name in list_other_member_projects(db, organization_id, user_id)]
    cached = _cached_project(key, organization_id)
    if cached in projects:
        projects.remove(cached)
        projects.insert(0, cached)
    for project_id in projects:
        found = load_in_project(db, organization_id, user_id, project_id, session_id)
        if found is not None:
            _remember(key, organization_id, project_id)
            return found
    raise session_not_found()


def active_session_project(
    db: Session, organization_id: str, user_id: str, session_id: uuid.UUID
) -> str:
    """The project of an active session the caller can reach; what a session header scopes
    a request to."""
    session = locate_session(db, organization_id, user_id, session_id)
    # What a call creates is recorded under the session and discarded with it, so only its
    # owner may name it; another member would otherwise put rows in the owner's discard.
    if str(session.user_id) != str(user_id):
        raise not_session_owner()
    if session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    return str(session.project_id)


def bind_dev_session(db: Session, session_id: Optional[str]) -> None:
    """Name the session the request's new rows are recorded under (see ``capture``)."""
    forget_request_approvals(db)
    if session_id:
        db.info[DEV_SESSION_INFO_KEY] = session_id
