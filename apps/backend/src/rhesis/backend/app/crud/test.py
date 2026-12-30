"""CRUD operations for tests."""

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Query, Session
from sqlalchemy.orm.attributes import set_committed_value

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import EntityType
from rhesis.backend.app.models.category import Category
from rhesis.backend.app.models.requirement import Requirement
from rhesis.backend.app.models.test import Test, test_test_set_association
from rhesis.backend.app.models.topic import Topic
from rhesis.backend.app.models.type_lookup import TypeLookup
from rhesis.backend.app.utils.crud_utils import (
    bulk_delete_by_ids,
    bulk_update,
    create_item,
    get_item,
    get_item_detail,
    get_items_detail,
    update_item,
)
from rhesis.backend.app.utils.hidden_rows import (
    exclude_metric_owned,
    is_current_test,
    is_kept_in_file,
    only_listed_tests,
)
from rhesis.backend.app.utils.query_utils import QueryBuilder, include


def get_test(
    db: Session, test_id: uuid.UUID, organization_id: str | None = None, user_id: str | None = None
) -> Optional[models.Test]:
    """Get test."""
    return get_item(db, models.Test, test_id, organization_id, user_id)


# Every many-to-one relationship TestDetail serializes -- see schemas/test.py.
# parent/source/organization/project are unused and intentionally excluded.
_TEST_RELATED_FIELDS = (
    include(models.Test.prompt),
    include(models.Test.test_type),
    include(models.Test.user),
    include(models.Test.assignee),
    include(models.Test.owner),
    include(models.Test.topic),
    include(models.Test.requirement),
    include(models.Test.category),
    include(models.Test.status),
)

# The nested references TestDetail serializes with their own counts/tags. Without this the
# derived loads also cascade into parent, source, organization and project, which it never shows.
_TEST_DERIVED_CASCADE = ("prompt", "requirement", "category")


def get_test_detail(
    db: Session, test_id: uuid.UUID, organization_id: str | None = None, user_id: str | None = None
) -> Optional[models.Test]:
    """Get test with all relationships loaded using optimized approach."""
    return get_item_detail(
        db,
        models.Test,
        test_id,
        organization_id,
        user_id,
        related_fields=_TEST_RELATED_FIELDS,
        derived_cascade=_TEST_DERIVED_CASCADE,
    )


def get_tests(
    db: Session,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    extra_filter: Callable[[Query], Query] = only_listed_tests,
) -> List[models.Test]:
    """Get tests, minus the Explorer-owned ones (those belong to the /explorer API).

    ``extra_filter`` hides the metric-owned ones and old versions of a file's tests; one of
    your own has to hide the metric-owned ones too."""
    # NOTE: No secondary_sort_by: Test.content sorting is a slow correlated subquery
    return get_items_detail(
        db,
        models.Test,
        skip,
        limit,
        sort_by,
        sort_order,
        filter,
        related_fields=_TEST_RELATED_FIELDS,
        derived_cascade=_TEST_DERIVED_CASCADE,
        organization_id=organization_id,
        user_id=user_id,
        exclude_explorer_rows=True,
        # Metric tuning cases are reachable only through their metric. The route
        # pairs this with the same filter on its X-Total-Count.
        extra_filter=extra_filter,
    )


def with_ids(test_ids: Query) -> Callable[[Query], Query]:
    """The tests whose id the given query returns, minus the metric-owned ones. Old versions of
    a file's tests stay: a run that used one links to it."""
    not_metric_owned = exclude_metric_owned(models.Test)
    return lambda query: not_metric_owned(query).filter(models.Test.id.in_(test_ids))


def create_test(
    db: Session,
    test: schemas.TestCreate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> models.Test:
    """Create test."""
    return create_item(db, models.Test, test, organization_id, user_id)


def stage_test(db: Session, params: Dict, prompt: Optional[models.Prompt] = None) -> models.Test:
    """Add a test to the session without flushing, for bulk creation that flushes in batches.

    Pass the *prompt* behind ``prompt_id`` when it is at hand: the embedding hook reads
    it on insert, and would otherwise fetch it from the database once per test.
    """
    test = models.Test(**params)
    if prompt is not None:
        set_committed_value(test, "prompt", prompt)
    db.add(test)
    return test


def get_file_test_versions(
    db: Session, test_set_id: uuid.UUID, keys: Sequence[str]
) -> List[models.Test]:
    """Every version of the tests with these keys in a test set kept as a file, deleted ones
    too: a version is one row for good."""
    return (
        QueryBuilder(db, models.Test)
        .with_deleted()
        .with_related(include(Test.topic), include(Test.requirement))
        .with_custom_filter(
            lambda q: q.filter(Test.file_test_set_id == test_set_id, Test.key.in_(keys))
        )
        .all()
    )


def get_files_of_tests(
    db: Session,
    organization_id: str,
    *,
    test_ids: Optional[Sequence[uuid.UUID]] = None,
    prompt_id: Optional[uuid.UUID] = None,
) -> Dict[uuid.UUID, Dict[str, Any]]:
    """The ``file_source`` of each of these tests, or of the tests with this prompt, that is
    kept in a file."""
    wanted = Test.prompt_id == prompt_id if test_ids is None else Test.id.in_(test_ids)
    rows = (
        db.query(Test.id, models.TestSet.file_source)
        .join(models.TestSet, models.TestSet.id == Test.file_test_set_id)
        .filter(wanted, Test.organization_id == organization_id, is_kept_in_file())
    )
    return dict(rows.all())


def get_tests_to_pull(db: Session, test_set_id: uuid.UUID) -> List[models.Test]:
    """The test set's tests, without deleted ones, with what a file says of them."""
    links = test_test_set_association
    return (
        QueryBuilder(db, models.Test)
        .with_related(include(Test.prompt), include(Test.requirement))
        .with_custom_filter(
            lambda q: q.join(links, links.c.test_id == Test.id).filter(
                links.c.test_set_id == test_set_id
            )
        )
        .all()
    )


#: What makes a test a new version: see ``services/content_hash.py``.
_VERSION_FIELDS = {"prompt_id", "requirement_id", "test_configuration", "test_parameters"}


def update_test(
    db: Session,
    test_id: uuid.UUID,
    test: Dict[str, Any],
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.Test]:
    """Update test and refresh parent test set attributes when metadata changes.

    ``test`` must be the resolved update payload (e.g. from
    ``resolve_test_entity_names``), not the raw API schema.
    """
    from rhesis.backend.app.services.test_set import update_test_set_attributes

    metadata_fields = {
        "requirement",
        "requirement_id",
        "topic",
        "topic_id",
        "category",
        "category_id",
        "test_type",
        "test_type_id",
    }
    should_refresh_attributes = bool(metadata_fields & set(test.keys()))

    db_test = update_item(db, models.Test, test_id, test, organization_id, user_id)
    if db_test is None:
        return None
    if db_test.content_hash and _VERSION_FIELDS & set(test):
        db_test.content_hash = None  # no longer the file's version: the next sync makes it again

    if should_refresh_attributes:
        affected_test_set_ids = (
            db.execute(
                select(test_test_set_association.c.test_set_id).where(
                    test_test_set_association.c.test_id == test_id,
                    test_test_set_association.c.organization_id == organization_id,
                )
            )
            .scalars()
            .all()
        )

        for test_set_id in affected_test_set_ids:
            update_test_set_attributes(
                db=db,
                test_set_id=str(test_set_id),
                organization_id=organization_id,
                user_id=user_id,
            )

    return db_test


def delete_test(
    db: Session, test_id: uuid.UUID, organization_id: str, user_id: str
) -> Optional[models.Test]:
    """
    Soft delete a test and update any associated test sets' attributes.

    The test is marked as deleted but remains in the database to preserve
    referential integrity with test runs, results, and other related data.
    """
    from rhesis.backend.app.crud import cascade as cascade_service
    from rhesis.backend.app.services.test_set import update_test_set_attributes

    # Get the test to be deleted
    db_test = get_item(db, models.Test, test_id, organization_id, user_id)
    if db_test is None:
        return None

    # Get all test sets that contain this test before deletion
    test_set_ids = db.execute(
        test_test_set_association.select().where(test_test_set_association.c.test_id == test_id)
    ).fetchall()

    affected_test_set_ids = [row.test_set_id for row in test_set_ids]

    # Cascade first, as delete_item does. This path soft-deletes by hand rather
    # than through delete_item because it has to recompute the affected test
    # sets afterwards, and skipping the cascade left a deleted test's
    # annotations and files behind -- rows the annotations hub would still list,
    # pointing at a test nobody can open.
    cascade_service.cascade_soft_delete(db, models.Test, test_id, organization_id)

    # Soft delete the test (preserves referential integrity)
    db_test.soft_delete()
    db.commit()
    db.refresh(db_test)

    # Update attributes for all affected test sets
    for test_set_id in affected_test_set_ids:
        update_test_set_attributes(
            db=db,
            test_set_id=str(test_set_id),
            organization_id=organization_id,
            user_id=user_id,
        )

    # Return the soft-deleted test
    return db_test


def soft_delete_unused_tests(
    db: Session, test_ids: List[uuid.UUID], removed_from: uuid.UUID
) -> List[uuid.UUID]:
    """Soft delete those of *test_ids* that nothing refers to, and return their ids.

    For tests just taken out of the *removed_from* test set. One stays when another set
    holds it, when it has results, traces or a derived test, when someone commented on,
    annotated, tagged, attached a file to or opened a task about it, or when the set was
    run while the test was in it: that run may still be writing its results.

    Does not commit, unlike ``bulk_delete_tests``.
    """
    referring_columns = [
        test_test_set_association.c.test_id,
        models.TestResult.test_id,
        models.Trace.test_id,
        models.Test.parent_id,
    ]
    queries = [select(column).where(column.in_(test_ids)) for column in referring_columns]
    queries += [
        select(ref.entity_id).where(
            ref.entity_id.in_(test_ids), ref.entity_type == EntityType.TEST.value
        )
        for ref in (
            models.Annotation,
            models.Comment,
            models.DevWorkItem,
            models.File,
            models.TaggedItem,
            models.Task,
        )
    ]
    # Looked up table by table: as NOT EXISTS clauses on the update, Postgres can pick a
    # plan that rescans each table once per test.
    in_use: Set[uuid.UUID] = set()
    for query in queries:
        in_use.update(db.scalars(query))

    criteria = [
        models.Test.id.in_([test_id for test_id in test_ids if test_id not in in_use]),
        models.Test.deleted_at.is_(None),
    ]
    last_run_at = db.scalar(
        select(func.max(models.TestRun.created_at))
        .join(models.TestConfiguration)
        .where(models.TestConfiguration.test_set_id == removed_from)
    )
    if last_run_at is not None:
        criteria.append(models.Test.created_at > last_run_at)

    return bulk_update(
        db,
        models.Test,
        criteria,
        {"deleted_at": datetime.now(timezone.utc)},
        synchronize_session=False,
    )


def bulk_delete_tests(
    db: Session,
    test_ids: List[uuid.UUID],
    organization_id: str,
    user_id: str,
) -> Dict[str, List[str]]:
    """
    Soft delete multiple tests in one transaction and recompute test-set
    attributes once per distinct affected test set (not once per deleted test).

    Deleting the same 25 tests one at a time (25 DELETE /tests/{id} requests)
    recomputes -- and re-UPDATEs -- a shared test set's attributes up to 25
    times, and those concurrent UPDATEs to the same row serialize at the
    database. Resolving the affected test sets across the whole batch up
    front and recomputing each exactly once avoids both problems.
    """
    from rhesis.backend.app.services.test_set import update_test_set_attributes

    if not test_ids:
        return {"deleted_ids": [], "not_found_ids": []}

    def _recompute_affected_test_sets(deleted_ids: List[uuid.UUID]) -> None:
        rows = db.execute(
            test_test_set_association.select().where(
                test_test_set_association.c.test_id.in_(deleted_ids),
                test_test_set_association.c.organization_id == organization_id,
            )
        ).fetchall()
        affected_test_set_ids = {row.test_set_id for row in rows}
        for test_set_id in affected_test_set_ids:
            update_test_set_attributes(
                db=db,
                test_set_id=str(test_set_id),
                organization_id=organization_id,
                user_id=user_id,
            )

    return bulk_delete_by_ids(
        db,
        models.Test,
        test_ids,
        organization_id=organization_id,
        user_id=user_id,
        on_deleted=_recompute_affected_test_sets,
    )


def get_test_facets(
    db: Session,
    *,
    organization_id: str,
    project_id: uuid.UUID | None = None,
    test_set_id: uuid.UUID | None = None,
) -> dict[str, list[str]]:
    """Return the distinct requirement/category/topic/test-type values that
    appear on at least one visible test.

    When *test_set_id* is provided, only tests linked to that set are
    considered, so a filter drawer offers exactly the values its grid can match.

    Every predicate on ``Test`` is spelled out here rather than left to the
    ambient listeners, because neither one covers this query shape: the
    soft-delete listener reads ``column_descriptions``, which for a
    column-narrowed select names the lookup table and not ``Test``, and the
    scope listener's ``with_loader_criteria`` is likewise keyed to the entities
    the ORM sees selected. Without these, soft-deleted and out-of-project tests
    would contribute filter options.
    """
    test_predicates = [
        Test.deleted_at.is_(None),
        Test.explorer_row.is_(False),
        Test.metric_id.is_(None),
        is_current_test(),
        Test.organization_id == organization_id,
    ]
    if project_id is not None:
        # Mirrors the ambient project predicate: org-wide rows carry no project.
        test_predicates.append(or_(Test.project_id == project_id, Test.project_id.is_(None)))

    def _distinct_names(entity_cls, fk_col, name_attr: str = "name") -> list[str]:
        col = getattr(entity_cls, name_attr)
        query = (
            db.query(col)
            .join(Test, fk_col == entity_cls.id)
            .filter(col.isnot(None), *test_predicates)
        )
        if test_set_id is not None:
            # The association table is tenant-scoped too, so it carries the org
            # predicate as well: Test being filtered already rules out
            # cross-org rows, but neither join should be the one thing holding
            # that line.
            query = query.join(
                test_test_set_association,
                test_test_set_association.c.test_id == Test.id,
            ).filter(
                test_test_set_association.c.test_set_id == test_set_id,
                test_test_set_association.c.organization_id == organization_id,
            )
        return [name for (name,) in query.distinct().order_by(col).all()]

    return {
        "requirements": _distinct_names(Requirement, Test.requirement_id),
        "categories": _distinct_names(Category, Test.category_id),
        "topics": _distinct_names(Topic, Test.topic_id),
        "test_types": _distinct_names(TypeLookup, Test.test_type_id, "type_value"),
    }


def get_test_requirement_id(db: Session, test_id: uuid.UUID) -> Optional[uuid.UUID]:
    row = db.query(Test.requirement_id).filter(Test.id == test_id).first()
    return row[0] if row else None


def get_test_keys(db: Session, test_run_id: uuid.UUID) -> List[Tuple[uuid.UUID, str]]:
    """The id and key of each test with results in the run that is kept in a file, deleted
    ones too: their results stay."""
    in_run = select(models.TestResult.test_id).where(models.TestResult.test_run_id == test_run_id)
    # select(), since db.query() leaves deleted rows out.
    rows = db.execute(select(Test.id, Test.key).where(Test.id.in_(in_run), Test.key.isnot(None)))
    return [(test_id, key) for test_id, key in rows]


def get_tests_with_prompts(db: Session, test_ids: List[uuid.UUID]) -> Dict[uuid.UUID, Test]:
    """Tests by id, with their prompt loaded."""
    if not test_ids:
        return {}
    rows = db.query(Test).options(include(Test.prompt)).filter(Test.id.in_(test_ids)).all()
    return {row.id: row for row in rows}
