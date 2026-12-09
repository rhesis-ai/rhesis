"""Saved targets: named metric targets in a project, which metrics reference by id.

They are part of metric authoring, so they take the metric capabilities.
"""

from typing import List
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.auth.rbac import project_id_from_scope
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.crud.saved_target import (
    create_saved_target,
    delete_saved_target,
    detach_deleted_metrics,
    get_saved_targets,
    metric_counts,
    metrics_using,
    update_saved_target,
)
from rhesis.backend.app.dependencies import get_tenant_context, get_tenant_db_session
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.saved_target import (
    SavedTarget,
    SavedTargetCreate,
    SavedTargetSaved,
    SavedTargetUpdate,
    SavedTargetUsage,
)
from rhesis.backend.app.services.saved_target import (
    SavedTargetInUse,
    SavedTargetNotFound,
    SavedTargetRefused,
    apply_to_metrics,
    resolve_saved_target,
    usage_rows,
)
from rhesis.backend.app.services.telemetry.span_attributes import target_key_warnings
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header

router = RhesisRouter(
    prefix="/saved_targets",
    tags=["saved_targets"],
    responses={404: {"description": "Not found"}},
    resource="metric",
)

_DUPLICATE_NAME = "A saved target with this name already exists in this project"
_NO_PROJECT = "A saved target belongs to a project: send the request with one (X-Project-Id)"


def _with_count(db: Session, saved: models.SavedTarget, model=SavedTarget):
    out = model.model_validate(saved)
    out.metric_count = metric_counts(db, [saved.id]).get(str(saved.id), 0)
    return out


def _found(
    db: Session, saved_target_id: UUID, organization_id: str, lock: bool = False
) -> models.SavedTarget:
    try:
        return resolve_saved_target(db, organization_id, saved_target_id=saved_target_id, lock=lock)
    except SavedTargetNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


def _warnings(db: Session, organization_id: str, saved: models.SavedTarget) -> List[str]:
    return target_key_warnings(
        db,
        organization_id,
        str(saved.project_id) if saved.project_id else None,
        {"target": saved.target},
    )


@router.get("/", response_model=List[SavedTarget])
@with_count_header(model=models.SavedTarget)
def read_saved_targets(
    response: Response,
    skip: int = 0,
    limit: int = 50,
    sort_by: str = "name",
    sort_order: str = "asc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """The project's saved targets, each with how many metrics use it."""
    organization_id, user_id = tenant_context
    rows = get_saved_targets(
        db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        organization_id=organization_id,
        user_id=user_id,
    )
    counts = metric_counts(db, [row.id for row in rows])
    out = []
    for row in rows:
        item = SavedTarget.model_validate(row)
        item.metric_count = counts.get(str(row.id), 0)
        out.append(item)
    return out


@router.get("/{saved_target_id}", response_model=SavedTarget)
def read_saved_target(
    saved_target_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, _ = tenant_context
    return _with_count(db, _found(db, saved_target_id, organization_id))


@router.get("/{saved_target_id}/metrics", response_model=List[SavedTargetUsage])
def read_saved_target_metrics(
    saved_target_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """The metrics that use the saved target: an edit to it changes what each one judges."""
    organization_id, _ = tenant_context
    return usage_rows(db, _found(db, saved_target_id, organization_id))


@router.post("/", response_model=SavedTargetSaved)
@handle_database_exceptions(entity_name="saved target", custom_unique_message=_DUPLICATE_NAME)
def create_saved_target_route(
    body: SavedTargetCreate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Save a target in the request's project. Its definition holds no pass rule: each metric
    that uses it keeps its own."""
    organization_id, user_id = tenant_context
    if project_id_from_scope(db) is None:
        raise HTTPException(status_code=422, detail=_NO_PROJECT)
    saved = create_saved_target(db, body.model_dump(), organization_id, user_id)
    out = _with_count(db, saved, SavedTargetSaved)
    out.warnings = _warnings(db, organization_id, saved)
    return out


@router.put("/{saved_target_id}", response_model=SavedTargetSaved)
@handle_database_exceptions(entity_name="saved target", custom_unique_message=_DUPLICATE_NAME)
def update_saved_target_route(
    saved_target_id: UUID,
    body: SavedTargetUpdate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Change a saved target. A new definition changes what every metric using it judges from
    their next run; ``metrics_updated`` names them. When one of them can't judge the new
    definition, nothing changes and the 422 says why."""
    organization_id, user_id = tenant_context
    saved = _found(db, saved_target_id, organization_id, lock=True)
    data = body.model_dump(exclude_unset=True)
    if data.get("name") is None:
        data.pop("name", None)
    updated: List[str] = []
    if data.get("target") is not None and data["target"] != saved.target:
        try:
            updated = apply_to_metrics(db, saved, data["target"])
        except SavedTargetRefused as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    elif "target" in data:
        data.pop("target")
    saved = update_saved_target(db, saved, data, user_id)
    out = _with_count(db, saved, SavedTargetSaved)
    out.metrics_updated = updated
    out.warnings = _warnings(db, organization_id, saved) if updated or "target" in data else []
    return out


@router.delete("/{saved_target_id}", response_model=SavedTarget)
def delete_saved_target_route(
    saved_target_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete a saved target no metric uses. One in use is refused (409), naming the metrics."""
    organization_id, user_id = tenant_context
    saved = _found(db, saved_target_id, organization_id, lock=True)
    users = [metric.name for metric in metrics_using(db, saved.id)]
    if users:
        error = SavedTargetInUse(saved.name, users)
        raise HTTPException(status_code=409, detail=str(error))
    detach_deleted_metrics(db, saved.id)
    return delete_saved_target(db, saved.id, organization_id, user_id)
