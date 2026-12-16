"""A group of work: opened or joined per checkout and branch, renamed, discarded.

Callers run these with the session scoped to the group's project.
"""

from collections import defaultdict
from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import DevSessionStatus, EntityType
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.utils.crud_utils import bulk_delete_by_ids

_TITLE_LENGTH = 200

# Runs first, so their results go before the tests and metrics they point at.
DISCARD_ORDER: tuple[tuple[str, type], ...] = (
    (EntityType.TEST_RUN.value, models.TestRun),
    (EntityType.TEST_SET.value, models.TestSet),
    (EntityType.TEST.value, models.Test),
    (EntityType.METRIC.value, models.Metric),
    (EntityType.SAVED_TARGET.value, models.SavedTarget),
    (EntityType.REQUIREMENT.value, models.Requirement),
    (EntityType.TAG.value, models.Tag),
)


def open_or_join(
    db: Session,
    *,
    user_id: str,
    project: models.Project,
    repo: dict,
    branch: str,
    title: Optional[str] = None,
) -> DevSession:
    """The caller's active group for this checkout and branch, made when there is none.
    A title renames it; a new group is named after its branch."""
    group = dev_session_crud.find_active_group(db, user_id, repo.get("checkout_id"), branch)
    if group is None:
        return dev_session_crud.create_dev_session(
            db,
            organization_id=project.organization_id,
            project_id=project.id,
            user_id=user_id,
            title=(title or branch)[:_TITLE_LENGTH],
            repo=repo,
            branch=branch,
        )
    if title and title != group.title:
        group.title = title[:_TITLE_LENGTH]
    dev_session_crud.touch(db, group.id)
    return group


def discard(db: Session, group: DevSession, organization_id: str, user_id: str) -> dict[str, int]:
    """Soft-delete everything the group created, through the usual cascades, so the recycle
    bin can bring it back, and end the group. Items it only used are left alone."""
    by_type: dict[str, list] = defaultdict(list)
    for entity_type, entity_id in dev_session_crud.created_items(db, group.id):
        by_type[entity_type].append(entity_id)
    deleted = {}
    for entity_type, model in DISCARD_ORDER:
        if by_type.get(entity_type):
            bulk_delete_by_ids(db, model, by_type[entity_type], organization_id, user_id)
            deleted[entity_type] = len(by_type[entity_type])
    group.status = DevSessionStatus.DISCARDED.value
    db.commit()
    return deleted
