"""A coding agent's work, grouped by checkout and git branch without anyone naming it.

Every route here acts on the group its checkout headers point at, which the rhesis CLI sends.
See ``services/dev_work/context``.
"""

from contextlib import contextmanager
from typing import Iterator, Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.quota_gates import require_job_capacity, require_quota
from rhesis.backend.app.auth.rbac import authorize, denial
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.constants import (
    DEV_WORK_RESOURCE_NAME,
    DEV_WORK_ROUTE_PREFIX,
    DEV_WORK_TAG,
    DevWorkError,
)
from rhesis.backend.app.crud.dev_work import get_dev_work
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.dependencies import (
    get_project_context,
    get_tenant_db_session,
    per_user_rate_limit,
)
from rhesis.backend.app.models.dev_work import DevWork
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.dev_run import RunAgentRequest
from rhesis.backend.app.schemas.dev_work import Discarded
from rhesis.backend.app.services.dev_run import start
from rhesis.backend.app.services.dev_work import service
from rhesis.backend.app.services.dev_work.context import STATE_GROUP
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem
from rhesis.backend.app.utils.execution_validation import handle_execution_error
from rhesis.backend.app.utils.rate_limit import EXECUTION_RATE_LIMIT

router = RhesisRouter(
    prefix=DEV_WORK_ROUTE_PREFIX,
    tags=[DEV_WORK_TAG],
    responses={404: {"description": "Not found"}},
    dependencies=[Depends(require_current_user_or_token)],
    resource=DEV_WORK_RESOURCE_NAME,
)


def no_work_context() -> DevWorkProblem:
    return DevWorkProblem(
        400,
        DevWorkError.NO_WORK_CONTEXT,
        "Rhesis does not know which repository, checkout and branch this call is for.",
        "Run the rhesis command from inside the agent's git repository.",
    )


@contextmanager
def _call_group(
    request: Request, db: Session, user: User, project_id: Optional[str]
) -> Iterator[DevWork]:
    """The call's group, with *db* scoped to its project for the block."""
    group_id = getattr(request.state, STATE_GROUP, None)
    if not group_id or not project_id:
        raise no_work_context()
    with temporary_project_scope(db, str(user.organization_id), str(user.id), project_id):
        group = get_dev_work(db, group_id)
        if group is None:
            raise no_work_context()
        yield group


@router.post(
    "/runs",
    **capability(Permission.TestRun.EXECUTE),
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
)
def run_agent(
    payload: RunAgentRequest,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_EXECUTIONS)),
    _job_capacity: None = Depends(require_job_capacity),
):
    """Run a test set on the developer's local agent, tagged cli (or local, for dev), with repeats.
    The test set and the function default to this branch's own."""
    with _call_group(request, db, current_user, project_id) as group:
        try:
            return start.run_agent(db, current_user, group, payload)
        except (DevWorkProblem, HTTPException):
            raise
        except Exception as error:
            raise handle_execution_error(error, operation="run the agent") from error


@router.post("/discard/preview", response_model=Discarded, **capability(Permission.DevWork.UPDATE))
def preview_discard(
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """What discarding this branch's work would delete and keep. Deletes nothing. A POST,
    since only a write joins the branch's work."""
    with _call_group(request, db, current_user, project_id) as group:
        plan = service.plan_discard(db, group)
        return Discarded(branch=group.branch, deleted=plan.counts(), kept=plan.kept)


@router.post("/discard", response_model=Discarded, **capability(Permission.DevWork.UPDATE))
def discard_work(
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    project_id: Optional[str] = Depends(get_project_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete what this checkout and branch's work created (tests, test sets, metrics,
    requirements, targets, runs, tags) to the recycle bin. What something outside the work
    uses is kept, such as a test the default branch's test set shows. The next call starts
    afresh."""
    with _call_group(request, db, current_user, project_id) as group:
        plan = service.plan_discard(db, group)
        principal = resolve_principal_from_request(current_user, request)
        # All or nothing: each type needs the permission its own DELETE route checks.
        for entity_type in plan.delete:
            needed = service.DELETE_PERMISSION[entity_type]
            if not authorize(principal, needed, project_id=group.project_id, db=db):
                raise denial(
                    needed,
                    request,
                    current_user,
                    f"Discarding this work deletes {entity_type} rows, which needs {needed}.",
                    project_id=group.project_id,
                )
        deleted = service.discard(
            db, group, plan, str(current_user.organization_id), str(current_user.id)
        )
        return Discarded(branch=group.branch, deleted=deleted, kept=plan.kept)
