"""A branch's work and its items."""

import uuid
from datetime import datetime, timezone
from typing import Any, Collection, Iterable, Optional

from sqlalchemy import or_, select, union, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DevWorkStatus, EntityType, WorkItemRole
from rhesis.backend.app.models.dev_work import ACTIVE_GROUP_INDEX, DevWork, DevWorkItem
from rhesis.backend.app.models.metric import Metric, requirement_metric_association
from rhesis.backend.app.models.requirement import Requirement
from rhesis.backend.app.models.status import Status
from rhesis.backend.app.models.tag import TaggedItem
from rhesis.backend.app.models.test import Test, test_test_set_association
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


def test_sets_shown_elsewhere(
    db: Session, test_set_ids: list[uuid.UUID], branch: str
) -> set[uuid.UUID]:
    """Of *test_set_ids*, those kept as a file that show the default branch's versions, or
    those of another branch than *branch*."""
    if not test_set_ids:
        return set()
    source = TestSet.file_source
    return set(
        db.scalars(
            select(TestSet.id).where(
                TestSet.id.in_(test_set_ids),
                TestSet.key.is_not(None),
                TestSet.deleted_at.is_(None),
                or_(
                    source["on_default_branch"].astext == "true",
                    source["branch"].astext.is_distinct_from(branch),
                ),
            )
        )
    )


def file_versions_to_run(
    db: Session, finished: Collection[str], inside: Collection[uuid.UUID]
) -> list[tuple[uuid.UUID, dict]]:
    """The test set, and the attributes naming the versions, of each run of a file that isn't
    in *inside* and has no status in *finished* yet."""
    rows = db.execute(
        select(TestConfiguration.test_set_id, TestConfiguration.attributes)
        .join(TestRun, TestRun.test_configuration_id == TestConfiguration.id)
        .outerjoin(Status, Status.id == TestRun.status_id)
        .where(
            TestConfiguration.attributes.has_key("versions"),
            TestRun.id.not_in(inside),
            TestRun.deleted_at.is_(None),
            or_(Status.name.is_(None), Status.name.not_in(finished)),
        )
    )
    return [(test_set_id, attributes) for test_set_id, attributes in rows]


def file_tests_used_outside(
    db: Session, test_ids: list[uuid.UUID], inside: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *test_ids*, the versions of a file's tests that its live test set shows, when that
    isn't in *inside*. Any other test goes, also from a test set someone else made."""
    if not test_ids:
        return set()
    links = test_test_set_association.c
    return set(
        db.scalars(
            select(Test.id)
            .join(test_test_set_association, links.test_id == Test.id)
            .join(TestSet, TestSet.id == links.test_set_id)
            .where(
                Test.id.in_(test_ids),
                Test.file_test_set_id == TestSet.id,
                TestSet.id.not_in(inside),
                TestSet.deleted_at.is_(None),
            )
        )
    )


def _used_outside(
    db: Session, column: Any, ids: list[uuid.UUID], user: Any, inside: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *ids*, those a live row holds in *column* whose *user* isn't in *inside*."""
    if not ids:
        return set()
    is_live = column.class_.deleted_at.is_(None)
    return set(
        db.scalars(select(column).where(column.in_(ids), user.not_in(inside), is_live).distinct())
    )


def requirements_used_outside(
    db: Session, requirement_ids: list[uuid.UUID], inside: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *requirement_ids*, those of a live test not in *inside*."""
    return _used_outside(db, Test.requirement_id, requirement_ids, Test.id, inside)


def saved_targets_used_outside(
    db: Session, saved_target_ids: list[uuid.UUID], inside: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *saved_target_ids*, those a live metric not in *inside* follows."""
    return _used_outside(db, Metric.saved_target_id, saved_target_ids, Metric.id, inside)


def metrics_used_outside(
    db: Session, metric_ids: list[uuid.UUID], inside: Collection[uuid.UUID]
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
    return set(db.scalars(union(by_set, tuned, by_requirement))) | _given_to_requirements(
        db, metric_ids, inside
    )


def _given_to_requirements(
    db: Session, metric_ids: list[uuid.UUID], inside: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *metric_ids*, those a requirement gets from the file of a live test set not in
    *inside*. Such a test set has no link to them."""
    files = db.scalars(
        select(TestSet.file_source["requirements"]).where(
            TestSet.file_source.has_key("requirements"),
            TestSet.id.not_in(inside),
            TestSet.deleted_at.is_(None),
        )
    )
    given = {metric_id for file in files for ids in file.values() for metric_id in ids}
    return {metric_id for metric_id in metric_ids if str(metric_id) in given}


def tags_used_outside(
    db: Session, tag_ids: list[uuid.UUID], inside: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Of *tag_ids*, those on a live item not in *inside*."""
    return _used_outside(db, TaggedItem.tag_id, tag_ids, TaggedItem.entity_id, inside)
