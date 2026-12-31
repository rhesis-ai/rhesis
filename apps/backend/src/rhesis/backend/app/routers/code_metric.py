"""Writing a code metric: try the code on recent traces, or have a model write it.

Mounted under ``/metrics`` with ``resource="metric"``. Saving one is an ordinary metric write.
Both routes read traces, so they need ``telemetry:read``, and a right to write metrics too,
because they run code and spend model tokens.
"""

from contextlib import contextmanager
from typing import Iterator

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.dependencies import (
    assert_project_access,
    get_tenant_context,
    get_tenant_db_session,
    per_user_rate_limit,
)
from rhesis.backend.app.error_handlers import PublicHTTPException, internal_error
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.routers.metric import metric_generation_model, require_metric_write
from rhesis.backend.app.schemas.code_metric import (
    CodeGenerated,
    CodeGenerateRequest,
    CodeTryRequest,
    CodeTryResult,
)
from rhesis.backend.app.schemas.metric import read_target
from rhesis.backend.app.services.telemetry.preview_slots import PreviewBusy, preview_slot
from rhesis.backend.app.utils.rate_limit import EXECUTION_RATE_LIMIT, GENERATION_RATE_LIMIT
from rhesis.sdk.models.base import BaseLLM

router = RhesisRouter(
    prefix="/metrics/code",
    tags=["metrics"],
    responses={404: {"description": "Not found"}},
    resource="metric",
)


@contextmanager
def _needs_the_sdk() -> Iterator[None]:
    try:
        yield
    except ImportError as e:  # a core install, which runs no metric
        raise PublicHTTPException(
            status_code=501, detail="Code metrics need the metrics SDK"
        ) from e


@router.post(
    "/try",
    response_model=CodeTryResult,
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
    **capability(Permission.Telemetry.READ),
)
def try_metric_code(
    body: CodeTryRequest,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Run a metric's code in the sandbox on up to five units its target picks in the
    project's latest traces, or on a built-in example when there are none. Nothing is saved.
    An error in the code is part of the answer. 422 says why the code can't run at all, and
    503 that the code runner is off or not answering."""
    with _needs_the_sdk():
        from rhesis.backend.app.services.code_metric.preview import try_code
        from rhesis.backend.app.services.code_metric.runner import CodeRunnerError

    organization_id, user_id = tenant_context
    project_id = assert_project_access(request, current_user, str(body.project_id), db=db)
    require_metric_write(request, current_user, project_id, db)
    try:
        read_target(body.target)
        with (
            preview_slot(str(current_user.id)),
            temporary_project_scope(db, organization_id, user_id, project_id),
        ):
            return try_code(db, organization_id, user_id, project_id, body)
    except PreviewBusy:
        raise HTTPException(
            status_code=429,
            detail="Too many tries at once; try again in a moment",
            headers={"Retry-After": "1"},
        ) from None
    except CodeRunnerError as e:
        raise PublicHTTPException(status_code=503, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


@router.post(
    "/generate",
    response_model=CodeGenerated,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
    **capability(Permission.Telemetry.READ),
)
def generate_metric_code(
    body: CodeGenerateRequest,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    model: BaseLLM = Depends(metric_generation_model),
):
    """Write a metric's code from a description, or change ``current_code`` as described. The
    model sees a few units of the project's latest traces, cut short. Nothing is saved or
    run: try the code next."""
    with _needs_the_sdk():
        from rhesis.backend.app.services.code_metric.generate import generate_code

    organization_id, user_id = tenant_context
    project_id = assert_project_access(request, current_user, str(body.project_id), db=db)
    require_metric_write(request, current_user, project_id, db)
    try:
        read_target(body.target)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    try:
        with temporary_project_scope(db, organization_id, user_id, project_id):
            return generate_code(db, model, organization_id, project_id, body)
    except QuotaExceededError:
        raise
    except ValueError as e:
        raise HTTPException(
            status_code=422,
            detail=f"The model's code can't run, even after one retry. Try again: {e}",
        ) from e
    except Exception as e:
        raise internal_error(
            e,
            context="writing metric code",
            status_code=502,
            public_detail="The generation model could not write the code. Try again in a moment.",
        ) from e
