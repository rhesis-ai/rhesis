"""Dev sessions (groups of work) and their items."""

import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DevSessionStatus, EntityType, SessionItemRole
from rhesis.backend.app.models.dev_session import DevSession, DevSessionItem
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet


def _now() -> datetime:
    # The database's now() is the transaction start, so rows written together would tie.
    return datetime.now(timezone.utc)


def create_dev_session(db: Session, **fields) -> DevSession:
    session = DevSession(created_at=_now(), updated_at=_now(), **fields)
    db.add(session)
    db.flush()
    return session


def get_dev_session(db: Session, session_id: uuid.UUID) -> Optional[DevSession]:
    return db.scalars(
        select(DevSession).where(DevSession.id == session_id, DevSession.deleted_at.is_(None))
    ).first()


def find_active_group(
    db: Session, user_id: str, checkout_id: Optional[str], branch: str
) -> Optional[DevSession]:
    """The caller's active group for this checkout and branch, in the request's project."""
    return db.scalars(
        select(DevSession)
        .where(
            DevSession.user_id == user_id,
            DevSession.status == DevSessionStatus.ACTIVE.value,
            DevSession.branch == branch,
            DevSession.repo["checkout_id"].astext.is_not_distinct_from(checkout_id),
            DevSession.deleted_at.is_(None),
        )
        .order_by(DevSession.updated_at.desc())
    ).first()


def touch(db: Session, session_id: uuid.UUID) -> None:
    """Mark the group as used now. A plain UPDATE, so no activity entry."""
    db.execute(update(DevSession).where(DevSession.id == session_id).values(updated_at=_now()))


def created_items(db: Session, session_id: uuid.UUID) -> list[tuple[str, uuid.UUID]]:
    rows = db.execute(
        select(DevSessionItem.entity_type, DevSessionItem.entity_id).where(
            DevSessionItem.dev_session_id == session_id,
            DevSessionItem.role == SessionItemRole.CREATED.value,
            DevSessionItem.deleted_at.is_(None),
        )
    ).all()
    return [(entity_type, entity_id) for entity_type, entity_id in rows]


def items_by_recency(
    db: Session, session_id: uuid.UUID, entity_type: str
) -> list[tuple[uuid.UUID, datetime]]:
    """(id, recorded at) of the group's live items of a type, newest first."""
    rows = db.execute(
        select(DevSessionItem.entity_id, DevSessionItem.created_at)
        .where(
            DevSessionItem.dev_session_id == session_id,
            DevSessionItem.entity_type == entity_type,
            DevSessionItem.deleted_at.is_(None),
        )
        .order_by(DevSessionItem.created_at.desc())
    ).all()
    return [(entity_id, created_at) for entity_id, created_at in rows]


def last_run_test_set(
    db: Session, session_id: uuid.UUID
) -> tuple[Optional[TestSet], Optional[datetime]]:
    """The live test set of the group's newest run that has one, and when that run was
    recorded."""
    row = db.execute(
        select(TestSet, DevSessionItem.created_at)
        .join(TestConfiguration, TestConfiguration.test_set_id == TestSet.id)
        .join(TestRun, TestRun.test_configuration_id == TestConfiguration.id)
        .join(DevSessionItem, DevSessionItem.entity_id == TestRun.id)
        .where(
            DevSessionItem.dev_session_id == session_id,
            DevSessionItem.entity_type == EntityType.TEST_RUN.value,
            DevSessionItem.deleted_at.is_(None),
            TestSet.deleted_at.is_(None),
        )
        .order_by(DevSessionItem.created_at.desc())
        .limit(1)
    ).first()
    return (row[0], row[1]) if row else (None, None)


def record_items(
    connection: Connection,
    *,
    dev_session_id: uuid.UUID,
    organization_id: Optional[str],
    project_id: Optional[str],
    entities: Iterable[tuple[str, uuid.UUID]],
    role: SessionItemRole,
) -> None:
    """Record *entities* under the group; an entity it already has is left as it is.

    Takes a connection so the flush listener can write inside the flush that created them.
    """
    rows = [
        {
            "dev_session_id": dev_session_id,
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
        pg_insert(DevSessionItem.__table__)
        .values(rows)
        .on_conflict_do_nothing(constraint="uq_dev_session_item_entity")
    )
    connection.execute(statement)
