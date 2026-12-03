"""CRUD operations for test run schedules."""

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import DateTime, String, cast, distinct, func, or_
from sqlalchemy.orm import Session, joinedload

from rhesis.backend.app import models
from rhesis.backend.app.models.test_run_schedule import ScheduleStatus, TestRunSchedule


def _schedules(db: Session):
    # Soft-deleted rows aren't filtered automatically outside QueryBuilder.
    return (
        db.query(TestRunSchedule)
        .options(
            joinedload(TestRunSchedule.test_set),
            joinedload(TestRunSchedule.endpoint),
            joinedload(TestRunSchedule.user),
        )
        .filter(TestRunSchedule.deleted_at.is_(None))
    )


def create_schedule(db: Session, schedule: TestRunSchedule) -> TestRunSchedule:
    """Add a schedule; tenant columns come from the session's scope. Flushes, no commit."""
    db.add(schedule)
    db.flush()
    return schedule


def schedule_names(db: Session, schedule_ids: Sequence[uuid.UUID]) -> Dict[str, Optional[str]]:
    """Each schedule's name by id. A schedule that is gone is absent: its runs outlive it."""
    if not schedule_ids:
        return {}
    rows = (
        db.query(TestRunSchedule.id, TestRunSchedule.timetable)
        .filter(TestRunSchedule.id.in_(list(schedule_ids)), TestRunSchedule.deleted_at.is_(None))
        .all()
    )
    return {str(schedule_id): (timetable or {}).get("name") for schedule_id, timetable in rows}


def set_schedule(
    db: Session,
    schedule: TestRunSchedule,
    timetable: dict[str, Any],
    status: ScheduleStatus,
    owner_id: uuid.UUID | None = None,
) -> TestRunSchedule:
    """Write a schedule's timetable and state. Flushes, no commit."""
    schedule.timetable = timetable
    schedule.status = status
    if owner_id is not None:
        schedule.user_id = owner_id
    db.flush()
    return schedule


def delete_schedule(db: Session, schedule: TestRunSchedule) -> TestRunSchedule:
    """Soft delete: the runs it started keep pointing at it. Flushes, no commit."""
    schedule.deleted_at = datetime.now(timezone.utc)
    db.flush()
    return schedule


def find_due_schedule_ids(
    db: Session, now: datetime, status: ScheduleStatus, project_id: uuid.UUID | None
) -> List[uuid.UUID]:
    """Schedules in ``project_id`` (``None``: project-less) whose next run is due by ``now``.

    Project RLS shows project-less rows in every project's scope too, hence the explicit filter.
    """
    project_filter = (
        TestRunSchedule.project_id.is_(None)
        if project_id is None
        else TestRunSchedule.project_id == project_id
    )
    next_run_at = TestRunSchedule.timetable["next_run_at"].astext
    rows = (
        db.query(TestRunSchedule.id)
        .filter(
            TestRunSchedule.deleted_at.is_(None),
            TestRunSchedule.status == status,
            project_filter,
            next_run_at.isnot(None),
            cast(next_run_at, DateTime(timezone=True)) <= now,
        )
        .all()
    )
    return [row.id for row in rows]


def lock_schedule(db: Session, schedule_id: uuid.UUID) -> bool:
    """Lock the schedule's row for this transaction, or ``False`` if another worker has it."""
    row = (
        db.query(TestRunSchedule.id)
        .filter(TestRunSchedule.id == schedule_id)
        .with_for_update(skip_locked=True)
        .first()
    )
    return row is not None


def get_schedule(
    db: Session, schedule_id: uuid.UUID, *, for_update: bool = False
) -> Optional[TestRunSchedule]:
    """A schedule that isn't deleted, or ``None``.

    ``for_update`` waits for and holds the row lock until commit, so a read-change-write of
    the timetable can't overwrite a change made in between (e.g. the dispatcher's next run).
    """
    query = _schedules(db).filter(TestRunSchedule.id == schedule_id)
    if for_update:
        # Locked on its own: FOR UPDATE can't cover the outer joins the loader adds.
        db.query(TestRunSchedule.id).filter(
            TestRunSchedule.id == schedule_id
        ).with_for_update().first()
        query = query.populate_existing()
    return query.first()


def list_schedules(
    db: Session,
    *,
    test_set_id: uuid.UUID | None = None,
    statuses: list[ScheduleStatus] | None = None,
) -> List[TestRunSchedule]:
    query = _schedules(db)
    if test_set_id is not None:
        from rhesis.backend.app.crud.tag import entity_tag_names
        from rhesis.backend.app.schemas.tag import EntityType

        # A schedule for a set tag names no test set, so filtering on the column alone
        # would report a set as unscheduled while a tag schedule runs it every night.
        query = query.filter(
            or_(
                TestRunSchedule.test_set_id == test_set_id,
                TestRunSchedule.test_set_tag.in_(
                    entity_tag_names(EntityType.TEST_SET, test_set_id)
                ),
            )
        )
    if statuses:
        query = query.filter(TestRunSchedule.status.in_(statuses))
    return query.order_by(TestRunSchedule.created_at).all()


def _runs_of(db: Session, schedule_id: uuid.UUID):
    return db.query(models.TestRun).filter(
        models.TestRun.schedule_id == schedule_id, models.TestRun.deleted_at.is_(None)
    )


def _started():
    """A run's start, a batch counting once."""
    return func.coalesce(
        models.TestRun.attributes["batch_id"].astext, cast(models.TestRun.id, String)
    )


def has_in_flight_run(
    db: Session, schedule_id: uuid.UUID, since: datetime, status_names: list[str]
) -> bool:
    """Whether the schedule has a run in ``status_names`` created after ``since``."""
    query = (
        _runs_of(db, schedule_id)
        .join(models.Status, models.TestRun.status_id == models.Status.id)
        .filter(models.Status.name.in_(status_names), models.TestRun.created_at >= since)
    )
    return db.query(query.exists()).scalar()


def count_schedule_runs(db: Session, schedule_id: uuid.UUID) -> int:
    """Times this schedule started runs on its own, for ``max_runs``."""
    return (
        _runs_of(db, schedule_id)
        .filter(models.TestRun.attributes["trigger"].astext == "schedule")
        .with_entities(func.count(distinct(_started())))
        .scalar()
    ) or 0


def count_schedule_starts(db: Session, schedule_id: uuid.UUID) -> int:
    """Every start of the schedule, "run now" included."""
    return _runs_of(db, schedule_id).with_entities(func.count(distinct(_started()))).scalar() or 0


def list_schedule_run_ids(db: Session, schedule_id: uuid.UUID) -> List[uuid.UUID]:
    return [row.id for row in _runs_of(db, schedule_id).with_entities(models.TestRun.id)]


def recent_schedule_runs(
    db: Session, schedule_id: uuid.UUID, limit: int = 10, offset: int = 0
) -> List[models.TestRun]:
    return (
        _runs_of(db, schedule_id)
        .options(joinedload(models.TestRun.status))
        .order_by(models.TestRun.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
