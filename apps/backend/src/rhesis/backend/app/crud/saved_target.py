"""CRUD operations for saved targets and the metrics that use them.

Import the functions directly::

    from rhesis.backend.app.crud.saved_target import get_saved_target
"""

import uuid
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from rhesis.backend.app import models
from rhesis.backend.app.utils.crud_utils import (
    bulk_update,
    create_item,
    delete_item,
    get_items_detail,
)


def _locked(query: Any) -> Any:
    # populate_existing: a row the session loaded before the lock is read again.
    return query.with_for_update().populate_existing()


def get_saved_target(
    db: Session, saved_target_id: uuid.UUID, organization_id: str, lock: bool = False
) -> Optional[models.SavedTarget]:
    """The live saved target with this id; None for a deleted or unknown one. With ``lock``,
    the row stays locked until the request commits, so an edit and a metric following it
    don't pass each other."""
    query = db.query(models.SavedTarget).filter(
        models.SavedTarget.id == saved_target_id,
        models.SavedTarget.organization_id == organization_id,
        models.SavedTarget.deleted_at.is_(None),
    )
    return _locked(query).first() if lock else query.first()


def live_saved_target(db: Session, saved_target_id: Any) -> Optional[models.SavedTarget]:
    """The saved target with this id unless it was deleted; the scope and RLS apply."""
    return (
        db.query(models.SavedTarget)
        .filter(
            models.SavedTarget.id == saved_target_id,
            models.SavedTarget.deleted_at.is_(None),
        )
        .first()
    )


def find_saved_target_by_name(
    db: Session, name: str, lock: bool = False
) -> Optional[models.SavedTarget]:
    """The live saved target with this name in the request's project (the scope filters it)."""
    query = db.query(models.SavedTarget).filter(
        models.SavedTarget.name == name, models.SavedTarget.deleted_at.is_(None)
    )
    return _locked(query).first() if lock else query.first()


def get_saved_targets(
    db: Session,
    skip: int = 0,
    limit: int = 50,
    sort_by: str = "name",
    sort_order: str = "asc",
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> List[models.SavedTarget]:
    return get_items_detail(
        db,
        models.SavedTarget,
        skip,
        limit,
        sort_by,
        sort_order,
        filter,
        organization_id=organization_id,
        user_id=user_id,
    )


def create_saved_target(
    db: Session, data: Dict[str, Any], organization_id: str, user_id: str
) -> models.SavedTarget:
    return create_item(
        db,
        models.SavedTarget,
        {**data, "updated_by_id": user_id},
        organization_id=organization_id,
        user_id=user_id,
    )


def update_saved_target(
    db: Session, saved_target: models.SavedTarget, data: Dict[str, Any], user_id: str
) -> models.SavedTarget:
    """Apply ``data`` to a loaded saved target. Who created it stays; who changed it is
    recorded apart. Written with the request's transaction."""
    for key, value in data.items():
        setattr(saved_target, key, value)
    if "target" in data:
        flag_modified(saved_target, "target")
    saved_target.updated_by_id = user_id
    db.flush()
    db.refresh(saved_target)
    return saved_target


def delete_saved_target(
    db: Session, saved_target_id: uuid.UUID, organization_id: str, user_id: str
) -> Optional[models.SavedTarget]:
    return delete_item(
        db, models.SavedTarget, saved_target_id, organization_id=organization_id, user_id=user_id
    )


def metrics_using(db: Session, saved_target_id: Any) -> List[models.Metric]:
    """The live metrics that follow the saved target, by name."""
    return (
        db.query(models.Metric)
        .filter(
            models.Metric.saved_target_id == saved_target_id,
            models.Metric.deleted_at.is_(None),
        )
        .order_by(models.Metric.name)
        .all()
    )


def detach_deleted_metrics(db: Session, saved_target_id: Any) -> List[uuid.UUID]:
    """Detach the deleted metrics that still point at the saved target, so deleting it for
    good isn't blocked by them. Each keeps its copy of the conditions."""
    return bulk_update(
        db,
        models.Metric,
        [
            models.Metric.saved_target_id == saved_target_id,
            models.Metric.deleted_at.is_not(None),
        ],
        {models.Metric.saved_target_id: None},
    )


def metric_counts(db: Session, saved_target_ids: List[Any]) -> Dict[str, int]:
    """Saved target id to how many live metrics follow it."""
    if not saved_target_ids:
        return {}
    rows = (
        db.query(models.Metric.saved_target_id, func.count(models.Metric.id))
        .filter(
            models.Metric.saved_target_id.in_(saved_target_ids),
            models.Metric.deleted_at.is_(None),
        )
        .group_by(models.Metric.saved_target_id)
        .all()
    )
    return {str(target_id): count for target_id, count in rows}


def set_metric_config(metric: models.Metric, config: Dict[str, Any]) -> None:
    """Store a new config on a loaded metric; it is written with the session's next flush."""
    metric.config = config
    flag_modified(metric, "config")
