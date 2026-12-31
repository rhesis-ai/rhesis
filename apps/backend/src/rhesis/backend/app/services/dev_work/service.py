"""A group of work: opened or joined per checkout and branch, and discarded.

Callers run these with the session scoped to the group's project.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.constants import DevWorkStatus, EntityType
from rhesis.backend.app.crud import dev_work as dev_work_crud
from rhesis.backend.app.models.dev_work import DevWork
from rhesis.backend.app.services.test_run import TERMINAL_RUN_STATUSES
from rhesis.backend.app.services.test_set import requirement_metric_ids, run_versions
from rhesis.backend.app.utils.crud_utils import bulk_delete_by_ids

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
#: The permission deleting each type needs, as its own DELETE route checks it. A saved
#: target belongs to the metric routes.
DELETE_PERMISSION: dict[str, str] = {
    EntityType.TEST_RUN.value: Permission.TestRun.DELETE,
    EntityType.TEST_SET.value: Permission.TestSet.DELETE,
    EntityType.TEST.value: Permission.Test.DELETE,
    EntityType.METRIC.value: Permission.Metric.DELETE,
    EntityType.SAVED_TARGET.value: Permission.Metric.DELETE,
    EntityType.REQUIREMENT.value: Permission.Requirement.DELETE,
    EntityType.TAG.value: Permission.Tag.DELETE,
}


@dataclass
class DiscardPlan:
    #: Ids to delete, by type.
    delete: dict[str, list] = field(default_factory=dict)
    #: How many of each type stay because something outside the work uses them.
    kept: dict[str, int] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        return {entity_type: len(ids) for entity_type, ids in self.delete.items()}


def open_or_join(
    db: Session,
    *,
    user_id: str,
    project: models.Project,
    repo: dict,
    branch: str,
) -> DevWork:
    """The caller's active group for this checkout and branch, made when there is none and
    named after its branch."""
    group = dev_work_crud.find_active_group(db, user_id, repo.get("checkout_id"), branch)
    if group is None:
        group = dev_work_crud.create_dev_work(
            db,
            organization_id=project.organization_id,
            project_id=project.id,
            user_id=user_id,
            repo=repo,
            branch=branch,
        )
        if group is not None:
            return group
        # A parallel first write opened it a moment ago: join that one.
        group = dev_work_crud.find_active_group(db, user_id, repo.get("checkout_id"), branch)
    dev_work_crud.touch(db, group.id)
    return group


def _playing_outside(db: Session, inside: set) -> set[UUID]:
    """The test sets, and the versions of tests and metrics, that unfinished runs outside the
    group play: a queued one reads them when it starts."""
    playing = set()
    for test_set_id, attributes in dev_work_crud.file_versions_to_run(
        db, TERMINAL_RUN_STATUSES, inside
    ):
        versions = run_versions(attributes) or {}
        playing.add(test_set_id)
        used = versions.get("tests", []) + versions.get("metrics", [])
        playing.update(UUID(i) for i in used + requirement_metric_ids(versions))
    return playing


def _used_outside(db: Session, group: DevWork, by_type: dict[str, list]) -> dict[str, set]:
    """What the group created that something outside it uses, by type."""
    inside = {entity_id for ids in by_type.values() for entity_id in ids}
    playing = _playing_outside(db, inside)
    test_sets = by_type[EntityType.TEST_SET.value]
    kept = {
        EntityType.TEST_SET.value: dev_work_crud.test_sets_shown_elsewhere(
            db, test_sets, group.branch
        )
        | playing.intersection(test_sets)
    }
    inside -= kept[EntityType.TEST_SET.value]
    # In this order: what one keeps is outside for the next, as a kept test needs its
    # requirement, and that its metrics.
    for entity_type, used_outside in (
        (EntityType.TEST.value, dev_work_crud.file_tests_used_outside),
        (EntityType.REQUIREMENT.value, dev_work_crud.requirements_used_outside),
        (EntityType.METRIC.value, dev_work_crud.metrics_used_outside),
        (EntityType.SAVED_TARGET.value, dev_work_crud.saved_targets_used_outside),
        (EntityType.TAG.value, dev_work_crud.tags_used_outside),
    ):
        ids = by_type[entity_type]
        kept[entity_type] = used_outside(db, ids, inside) | playing.intersection(ids)
        inside -= kept[entity_type]
    return kept


def plan_discard(db: Session, group: DevWork) -> DiscardPlan:
    """What a discard deletes: everything the group created, except what something outside
    the group now uses. Items it only used are never in it."""
    by_type: dict[str, list] = defaultdict(list)
    for entity_type, entity_id in dev_work_crud.created_items(db, group.id):
        by_type[entity_type].append(entity_id)
    plan = DiscardPlan()
    in_use = _used_outside(db, group, by_type)
    for entity_type, _ in DISCARD_ORDER:
        used = in_use.get(entity_type, set())
        ids = [i for i in by_type.get(entity_type, []) if i not in used]
        if ids:
            plan.delete[entity_type] = ids
        if used:
            plan.kept[entity_type] = len(used)
    return plan


def discard(
    db: Session, group: DevWork, plan: DiscardPlan, organization_id: str, user_id: str
) -> dict[str, int]:
    """Soft-delete what *plan* names, through the usual cascades, so the recycle bin can
    bring it back, and end the group."""
    for entity_type, model in DISCARD_ORDER:
        if plan.delete.get(entity_type):
            bulk_delete_by_ids(db, model, plan.delete[entity_type], organization_id, user_id)
    group.status = DevWorkStatus.DISCARDED.value
    db.commit()
    return plan.counts()
