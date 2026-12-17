"""A branch's work and its items."""

import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import select, union, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DevWorkStatus, EntityType, WorkItemRole
from rhesis.backend.app.models.dev_work import ACTIVE_GROUP_INDEX, DevWork, DevWorkItem
from rhesis.backend.app.models.metric import requirement_metric_association
from rhesis.backend.app.models.requirement import Requirement
from rhesis.backend.app.models.tag import TaggedItem
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet, test_set_metric_association


def _now() -> datetime:
    # The database's now() is the transaction start, so rows written together would tie.
    return datetime.now(timezone.utc)


def create_dev_work(db: Session, **fields) -> Optional[DevWork]:
    """The new group, or None when a parallel call just opened the same one."""
    work = DevWork(created_at=_now(), updated_at=_now(), **fields)
    try:
        with db.begin_nested():
            db.add(work)
            db.flush()
    except IntegrityError as error:
        if ACTIVE_GROUP_INDEX not in str(error.orig):
            raise
        return None
    return work


def get_dev_work(db: Session, work_id: uuid.UUID) -> Optional[DevWork]:
    return db.scalars(
        select(DevWork).where(DevWork.id == work_id, DevWork.deleted_at.is_(None))
    ).first()


def find_active_group(
    db: Session, user_id: str, checkout_id: Optional[str], branch: str
) -> Optional[DevWork]:
    """The caller's active group for this checkout and branch, in the request's project."""
    return db.scalars(
        select(DevWork)
        .where(
            DevWork.user_id == user_id,
            DevWork.status == DevWorkStatus.ACTIVE.value,
            DevWork.branch == branch,
            DevWork.repo["checkout_id"].astext.is_not_distinct_from(checkout_id),
            DevWork.deleted_at.is_(None),
        )
        .order_by(DevWork.updated_at.desc())
    ).first()


def touch(db: Session, work_id: uuid.UUID) -> None:
    """Mark the group as used now. A plain UPDATE, so no activity entry."""
    db.execute(update(DevWork).where(DevWork.id == work_id).values(updated_at=_now()))


def created_items(db: Session, work_id: uuid.UUID) -> list[tuple[str, uuid.UUID]]:
    rows = db.execute(
        select(DevWorkItem.entity_type, DevWorkItem.entity_id).where(
            DevWorkItem.dev_work_id == work_id,
            DevWorkItem.role == WorkItemRole.CREATED.value,
            DevWorkItem.deleted_at.is_(None),
        )
    ).all()
    return [(entity_type, entity_id) for entity_type, entity_id in rows]


def items_by_recency(
    db: Session, work_id: uuid.UUID, entity_type: str
) -> list[tuple[uuid.UUID, datetime]]:
    """(id, recorded at) of the group's live items of a type, newest first."""
    rows = db.execute(
        select(DevWorkItem.entity_id, DevWorkItem.created_at)
        .where(
            DevWorkItem.dev_work_id == work_id,
            DevWorkItem.entity_type == entity_type,
            DevWorkItem.deleted_at.is_(None),
        )
        .order_by(DevWorkItem.created_at.desc())
    ).all()
    return [(entity_id, created_at) for entity_id, created_at in rows]


def last_run_test_set(
    db: Session, work_id: uuid.UUID
) -> tuple[Optional[TestSet], Optional[datetime]]:
    """The live test set of the group's newest run that has one, and when that run was
    recorded."""
    row = db.execute(
        select(TestSet, DevWorkItem.created_at)
        .join(TestConfiguration, TestConfiguration.test_set_id == TestSet.id)
        .join(TestRun, TestRun.test_configuration_id == TestConfiguration.id)
        .join(DevWorkItem, DevWorkItem.entity_id == TestRun.id)
        .where(
            DevWorkItem.dev_work_id == work_id,
            DevWorkItem.entity_type == EntityType.TEST_RUN.value,
            DevWorkItem.deleted_at.is_(None),
            TestSet.deleted_at.is_(None),
        )
        .order_by(DevWorkItem.created_at.desc())
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else (None, None)


def record_items(
    connection: Connection,
    *,
    dev_work_id: uuid.UUID,
    organization_id: Optional[str],
    project_id: Optional[str],
    entities: Iterable[tuple[str, uuid.UUID]],
    role: WorkItemRole,
) -> None:
    """Record *entities* under the group; an entity it already has is left as it is.

    Takes a connection so the flush listener can write inside the flush that created them.
    """
    rows = [
        {
            "dev_work_id": dev_work_id,
            "organization_id": organization_id,
            "project_id": project_id,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "role": role.value,
            "created_at": _now(),
        }
        for entity_type, entity_id in entities
    ]
    if not rows:
        return
    statement = (
        pg_insert(DevWorkItem.__table__)
        .values(rows)
        .on_conflict_do_nothing(constraint="uq_dev_work_item_entity")
    )
    connection.execute(statement)


def metrics_used_outside(
    db: Session, metric_ids: list[uuid.UUID], inside: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *metric_ids*, those a live test set or requirement not in *inside* uses."""
    if not metric_ids:
        return set()
    links = test_set_metric_association.c
    by_set = (
        select(links.metric_id)
        .join(TestSet, TestSet.id == links.test_set_id)
        .where(
            links.metric_id.in_(metric_ids),
            TestSet.id.not_in(inside),
            TestSet.deleted_at.is_(None),
        )
    )
    tuned = select(TestSet.metric_id).where(
        TestSet.metric_id.in_(metric_ids), TestSet.id.not_in(inside), TestSet.deleted_at.is_(None)
    )
    links = requirement_metric_association.c
    by_requirement = (
        select(links.metric_id)
        .join(Requirement, Requirement.id == links.requirement_id)
        .where(
            links.metric_id.in_(metric_ids),
            Requirement.id.not_in(inside),
            Requirement.deleted_at.is_(None),
        )
    )
    return set(db.scalars(union(by_set, tuned, by_requirement)))


def tags_used_outside(
    db: Session, tag_ids: list[uuid.UUID], inside: list[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *tag_ids*, those on a live item not in *inside*."""
    if not tag_ids:
        return set()
    return set(
        db.scalars(
            select(TaggedItem.tag_id)
            .where(
                TaggedItem.tag_id.in_(tag_ids),
                TaggedItem.entity_id.not_in(inside),
                TaggedItem.deleted_at.is_(None),
            )
            .distinct()
        )
    )
