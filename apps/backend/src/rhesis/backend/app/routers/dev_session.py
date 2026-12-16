"""A coding agent's work, grouped by checkout and git branch without anyone naming it.

Every route here acts on the group its checkout headers point at, which the rhesis CLI sends.
See ``services/dev_session/context``.
"""

from contextlib import contextmanager
from typing import Iterator, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.constants import (
    DEV_SESSION_RESOURCE_NAME,
    DEV_SESSION_ROUTE_PREFIX,
    DEV_SESSION_TAG,
    DevSessionError,
)
from rhesis.backend.app.crud.dev_session import get_dev_session
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.dependencies import get_project_context, get_tenant_db_session
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.dev_run import RunAgentRequest
from rhesis.backend.app.schemas.dev_session import Discarded
from rhesis.backend.app.services.dev_run import start
from rhesis.backend.app.services.dev_session import service
from rhesis.backend.app.services.dev_session.context import STATE_GROUP
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.app.utils.execution_validation import handle_execution_error

router = RhesisRouter(
    prefix=DEV_SESSION_ROUTE_PREFIX,
    tags=[DEV_SESSION_TAG],
    responses={404: {"description": "Not found"}},
    dependencies=[Depends(require_current_user_or_token)],
    resource=DEV_SESSION_RESOURCE_NAME,
)


def no_work_context() -> DevSessionProblem:
    return DevSessionProblem(
        400,
        DevSessionError.NO_WORK_CONTEXT,
        "Rhesis does not know which repository, checkout and branch this call is for.",
        "Run the rhesis command from inside the agent's git repository.",
    )


@contextmanager
def _call_group(
    request: Request, db: Session, user: User, project_id: Optional[str]
) -> Iterator[DevSession]:
    """The call's group, with *db* scoped to its project for the block."""
    group_id = getattr(request.state, STATE_GROUP, None)
    if not group_id or not project_id:
        raise no_work_context()
    with temporary_project_scope(db, str(user.organization_id), str(user.id), project_id):
        group = get_dev_session(db, group_id)
        if group is None:
            raise no_work_context()
        yield group


@router.post("/runs", **capability(Permission.TestRun.EXECUTE))
def run_agent(
    payload: RunAgentRequest,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Run a test set on the developer's local agent, tagged local, with repeats. The test set
    and the function default to this branch's own; the answer carries the estimate."""
    with _call_group(request, db, current_user, project_id) as group:
        try:
            return start.run_agent(db, current_user, group, payload)
        except (DevSessionProblem, HTTPException):
            raise
        except Exception as error:
            raise handle_execution_error(error, operation="run the agent") from error


@router.post("/discard", response_model=Discarded, **capability(Permission.DevSession.UPDATE))
def discard_work(
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete what this checkout and branch's work created (tests, test sets, metrics,
    requirements, targets, runs, tags) to the recycle bin. The next call starts afresh."""
    with _call_group(request, db, current_user, project_id) as group:
        deleted = service.discard(
            db, group, str(current_user.organization_id), str(current_user.id)
        )
        return Discarded(branch=group.branch, deleted=deleted)
