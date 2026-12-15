"""Dev sessions, their items and their timeline events."""

import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import EntityType, SessionItemRole
from rhesis.backend.app.models.dev_session import DevSession, DevSessionEvent, DevSessionItem


def _now() -> datetime:
    # The database's now() is the transaction start, so rows written together would tie.
    return datetime.now(timezone.utc)


def create_dev_session(db: Session, **fields) -> DevSession:
    session = DevSession(created_at=_now(), **fields)
    db.add(session)
    db.flush()
    return session


def get_dev_session(db: Session, session_id: uuid.UUID) -> Optional[DevSession]:
    return db.scalars(
        select(DevSession).where(DevSession.id == session_id, DevSession.deleted_at.is_(None))
    ).first()


def list_dev_sessions(
    db: Session, *, status: Optional[str], skip: int, limit: int
) -> tuple[list[DevSession], int]:
    """Newest first, in the request's project scope."""
    criteria = [DevSession.deleted_at.is_(None)]
    if status:
        criteria.append(DevSession.status == status)
    total = db.scalar(select(func.count()).select_from(DevSession).where(*criteria)) or 0
    rows = db.scalars(
        select(DevSession)
        .where(*criteria)
        .order_by(DevSession.created_at.desc())
        .offset(skip)
        .limit(limit)
    ).all()
    return list(rows), total


def add_event(
    db: Session,
    session: DevSession,
    kind: str,
    data: dict,
    *,
    entity_type: Optional[str] = None,
    entity_id: Optional[uuid.UUID] = None,
) -> DevSessionEvent:
    event = DevSessionEvent(
        dev_session_id=session.id,
        organization_id=session.organization_id,
        project_id=session.project_id,
        kind=kind,
        data=data,
        entity_type=entity_type,
        entity_id=entity_id,
        created_at=_now(),
    )
    db.add(event)
    db.flush()
    return event


def recent_events(db: Session, session_id: uuid.UUID, limit: int) -> list[DevSessionEvent]:
    """The last *limit* events, oldest first."""
    rows = db.scalars(
        select(DevSessionEvent)
        .where(DevSessionEvent.dev_session_id == session_id, DevSessionEvent.deleted_at.is_(None))
        .order_by(DevSessionEvent.created_at.desc(), DevSessionEvent.id.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


def events_of_kinds(
    db: Session, session_id: uuid.UUID, kinds: Iterable[str], limit: int
) -> list[DevSessionEvent]:
    """The session's events of *kinds*, oldest first, at most the last *limit*."""
    rows = db.scalars(
        select(DevSessionEvent)
        .where(
            DevSessionEvent.dev_session_id == session_id,
            DevSessionEvent.kind.in_(list(kinds)),
            DevSessionEvent.deleted_at.is_(None),
        )
        .order_by(DevSessionEvent.created_at.desc(), DevSessionEvent.id.desc())
        .limit(limit)
    ).all()
    return list(reversed(rows))


def session_items(db: Session, session_id: uuid.UUID) -> list[DevSessionItem]:
    """Everything the session created or used, oldest first."""
    rows = db.scalars(
        select(DevSessionItem)
        .where(DevSessionItem.dev_session_id == session_id, DevSessionItem.deleted_at.is_(None))
        .order_by(DevSessionItem.created_at, DevSessionItem.id)
    ).all()
    return list(rows)


def names_by_id(db: Session, model: type, ids: Iterable[uuid.UUID]) -> dict[str, str]:
    """``{id: name}`` for the rows of *model* (one with a ``name``) that still exist."""
    ids = list(ids)
    if not ids:
        return {}
    rows = db.execute(
        select(model.id, model.name).where(model.id.in_(ids), model.deleted_at.is_(None))
    ).all()
    return {str(row_id): name or "" for row_id, name in rows}


def count_events(db: Session, session_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(DevSessionEvent)
            .where(
                DevSessionEvent.dev_session_id == session_id,
                DevSessionEvent.deleted_at.is_(None),
            )
        )
        or 0
    )


def item_counts(db: Session, session_id: uuid.UUID) -> list[tuple[str, str, int]]:
    """``(role, entity_type, count)`` for the session's items."""
    rows = db.execute(
        select(DevSessionItem.role, DevSessionItem.entity_type, func.count())
        .where(DevSessionItem.dev_session_id == session_id, DevSessionItem.deleted_at.is_(None))
        .group_by(DevSessionItem.role, DevSessionItem.entity_type)
        .order_by(DevSessionItem.role, DevSessionItem.entity_type)
    ).all()
    return [(role, entity_type, count) for role, entity_type, count in rows]


def created_items(db: Session, session_id: uuid.UUID) -> list[tuple[str, uuid.UUID]]:
    rows = db.execute(
        select(DevSessionItem.entity_type, DevSessionItem.entity_id).where(
            DevSessionItem.dev_session_id == session_id,
            DevSessionItem.role == SessionItemRole.CREATED.value,
            DevSessionItem.deleted_at.is_(None),
        )
    ).all()
    return [(entity_type, entity_id) for entity_type, entity_id in rows]


def last_created_at(
    db: Session, session_id: uuid.UUID, *, test_runs: bool
) -> Optional[datetime]:
    """When the session last created a test run (``test_runs``), or anything else."""
    is_run = DevSessionItem.entity_type == EntityType.TEST_RUN.value
    return db.scalar(
        select(func.max(DevSessionItem.created_at)).where(
            DevSessionItem.dev_session_id == session_id,
            DevSessionItem.role == SessionItemRole.CREATED.value,
            DevSessionItem.deleted_at.is_(None),
            is_run if test_runs else ~is_run,
        )
    )


def record_items(
    connection: Connection,
    *,
    dev_session_id: uuid.UUID,
    organization_id: Optional[str],
    project_id: Optional[str],
    entities: Iterable[tuple[str, uuid.UUID]],
    role: SessionItemRole,
) -> None:
    """Record *entities* under the session; an entity it already has is left as it is.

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
            # Approvals are compared with it, and the server's now() is the transaction start.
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
