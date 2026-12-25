import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas

# Imported as a module rather than by name: this file's own public
# get_explorer_test_sets() wraps the crud function of the same name.
from rhesis.backend.app.crud import explorer as crud_explorer
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_metric as test_metric_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.schemas.explorer import (
    ExportExplorerTestSetResponse,
    ImportExplorerTestSetResponse,
    TestTreeNode,
    TopicNode,
)
from rhesis.backend.app.schemas.explorer_metadata import (
    is_topic_marker,
    parse_explorer_adaptive_settings,
)
from rhesis.backend.app.services.explorer.topics import create_topic_node
from rhesis.backend.app.services.explorer.utils import (
    _db_test_to_node,
    build_test_tree,
    test_node,
    topic_path,
)
from rhesis.backend.app.services.test import create_test_set_associations
from rhesis.backend.app.services.test_spec import resolve_spec_fields, spec_columns, stored_spec
from rhesis.backend.app.utils.crud_utils import (
    bulk_delete_by_ids,
    get_or_create_topic,
)

logger = logging.getLogger(__name__)


def get_tree_nodes(
    db: Session,
    test_set_id: UUID,
    organization_id: str,
    user_id: str,
) -> List[TestTreeNode]:
    """Get all nodes in the tree (both tests and topic markers).

    Returns the complete tree as a flat list of TestTreeNode objects.
    """
    tree_data = build_test_tree(db, test_set_id, organization_id, user_id)
    return list(tree_data)


def get_tree_tests(
    db: Session,
    test_set_id: UUID,
    organization_id: str,
    user_id: str,
    topic: str | None = None,
) -> List[TestTreeNode]:
    """Get only test nodes (excludes topic markers).

    Parameters
    ----------
    topic : str, optional
        If provided, only returns tests under this topic path.
    """
    tree_data = build_test_tree(db, test_set_id, organization_id, user_id)

    if topic:
        return tree_data.topics.get_tests(TopicNode(path=topic), recursive=True)

    return tree_data.get_tests()


def get_tree_topics(
    db: Session,
    test_set_id: UUID,
    organization_id: str,
    user_id: str,
) -> List[TopicNode]:
    """Get all topics in the tree as TopicNode objects.

    Returns the hierarchical topic structure derived from topic markers.
    """
    tree_data = build_test_tree(db, test_set_id, organization_id, user_id, with_results=False)
    return tree_data.topics.get_all()


def get_explorer_test_sets(
    db: Session,
    organization_id: str,
    skip: int = 0,
    limit: int = 100,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: Optional[str] = None,
) -> List[models.TestSet]:
    """Get all test sets flagged as Explorer-owned.

    Queries test sets whose ``explorer_row`` column is ``true``.

    Parameters
    ----------
    db : Session
        Database session
    organization_id : str
        Organization ID for tenant isolation
    skip : int
        Number of records to skip (pagination offset)
    limit : int
        Maximum number of records to return
    sort_by : str
        Field to sort by
    sort_order : str
        Sort direction ('asc' or 'desc')
    filter : str, optional
        OData filter expression

    Returns
    -------
    List[models.TestSet]
        Test sets flagged as Explorer-owned
    """
    test_sets = crud_explorer.get_explorer_test_sets(
        db=db,
        organization_id=organization_id,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
    )

    logger.info(f"Found {len(test_sets)} explorer test sets for organization={organization_id}")

    return test_sets


def create_explorer_test_set(
    db: Session,
    organization_id: str,
    user_id: str,
    name: str,
    description: Optional[str] = None,
) -> models.TestSet:
    """Create a new test set for Explorer.

    Flagged via ``mark_test_set_as_explorer`` (``explorer_row``).

    Parameters
    ----------
    db : Session
        Database session
    organization_id : str
        Organization ID for tenant isolation
    user_id : str
        User ID for ownership
    name : str
        Test set name
    description : str, optional
        Test set description

    Returns
    -------
    models.TestSet
        The created test set
    """
    test_set_data = schemas.TestSetCreate(
        name=name,
        description=description,
    )
    new_set = test_set_crud.create_test_set(
        db=db,
        test_set=test_set_data,
        organization_id=organization_id,
        user_id=user_id,
    )
    return crud_explorer.mark_test_set_as_explorer(db, new_set)


def is_explorer_test_set(test_set: models.TestSet) -> bool:
    """True if the test set is Explorer-owned."""
    return bool(test_set.explorer_row)


def _delete_session_tests(
    db: Session,
    test_set_ids: List[UUID],
    organization_id: str,
    user_id: str,
) -> None:
    """Soft-delete the tests belonging to Explorer sessions that are being deleted.

    Explorer tests -- including the topic-marker rows that carry the tree -- are
    owned by their session: both import and export copy rows rather than share
    them, so no other test set references them. Leaving them behind strands them
    in the global /tests list with no session to reach them from.
    """
    test_ids = crud_explorer.get_test_ids_in_test_sets(db, test_set_ids, organization_id)
    if not test_ids:
        return
    test_crud.bulk_delete_tests(
        db,
        test_ids,
        organization_id=organization_id,
        user_id=user_id,
    )


def delete_explorer_test_set(
    db: Session,
    test_set_identifier: str,
    organization_id: str,
    user_id: str,
) -> models.TestSet:
    """Delete a test set that is configured for Explorer, along with its tests.

    Resolves the test set by UUID, nano_id, or slug. Raises ValueError if the
    set is missing or is not flagged as Explorer-owned.
    """
    db_test_set = test_set_crud.resolve_test_set(test_set_identifier, db, organization_id)
    if db_test_set is None:
        raise ValueError("Test set not found with provided identifier")
    if not is_explorer_test_set(db_test_set):
        raise ValueError("Test set is not configured for Explorer")

    # Build the response payload before deleting to avoid response serialization
    # touching an expired/deleted SQLAlchemy instance after commit.
    payload = schemas.TestSet.model_validate(db_test_set)

    _delete_session_tests(db, [db_test_set.id], organization_id, user_id)

    deleted = test_set_crud.delete_test_set(
        db,
        test_set_id=db_test_set.id,
        organization_id=organization_id,
        user_id=user_id,
    )
    if deleted is None:
        raise ValueError("Test set not found with provided identifier")
    return payload


def bulk_delete_explorer_test_sets(
    db: Session,
    test_set_ids: List[UUID],
    organization_id: str,
    user_id: str,
) -> dict:
    """Delete multiple Explorer test sets at once, along with their tests.

    Any id that doesn't resolve to a test set flagged as Explorer-owned is
    reported back in "not_found_ids" rather than deleted -- same guard
    delete_explorer_test_set() enforces per-item, applied to the batch
    up front so bulk_delete_by_ids() only ever touches valid ids.
    """
    if not test_set_ids:
        return {"deleted_ids": [], "not_found_ids": []}

    candidates = crud_explorer.get_test_sets_by_ids(db, test_set_ids, organization_id)
    valid_ids = [ts.id for ts in candidates if is_explorer_test_set(ts)]

    _delete_session_tests(db, valid_ids, organization_id, user_id)

    result = bulk_delete_by_ids(
        db,
        models.TestSet,
        valid_ids,
        organization_id=organization_id,
        user_id=user_id,
    )
    valid_id_strs = {str(i) for i in valid_ids}
    skipped_ids = [str(i) for i in test_set_ids if str(i) not in valid_id_strs]
    result["not_found_ids"] = result["not_found_ids"] + skipped_ids
    return result


#: Test columns a copy carries over besides the spec's.
_COPIED_COLUMNS = ("requirement_id", "language_code", "test_parameters", "origin")


def _copy_fields(db_test: models.Test) -> Tuple[Dict[str, Any], int]:
    """The columns a copy of ``db_test`` is created with, and how many message files it lost.

    The whole test goes across: messages (history too), the simulation, expectations, the
    test's own metrics with their ids kept, and its attached metrics. Files on messages stay
    behind: they belong to the source test.
    """
    spec = stored_spec(db_test)
    stripped = sum(len(message.files) for message in spec.messages)
    if stripped:
        messages = [message.model_copy(update={"files": []}) for message in spec.messages]
        spec = spec.model_copy(update={"messages": messages})
    fields = spec_columns(spec)
    fields["attached_metric_ids"] = list(db_test.attached_metric_ids)
    fields.update({column: getattr(db_test, column) for column in _COPIED_COLUMNS})
    fields["test_metadata"] = db_test.test_metadata or None
    return fields, stripped


@dataclass
class _CopyCounts:
    copied: int = 0
    skipped: int = 0
    skipped_files: int = 0
    skipped_test_ids: List[str] = field(default_factory=list)


def _copy_test_set_tests(
    db: Session,
    source_test_set_id: UUID,
    write: Callable[[models.Test, Dict[str, Any]], None],
) -> _CopyCounts:
    """Walk a test set's tests and hand each one, with its copy's columns, to ``write``.

    Shared by import and export, which differ only in where ``write`` puts the copy.
    Topic markers are skipped, and so is a test whose write fails.
    """
    counts = _CopyCounts()
    # Must stay within test_set_crud.get_test_set_tests pagination max (100).
    batch_size = 100
    skip = 0

    while True:
        items, total = test_set_crud.get_test_set_tests(
            db=db,
            test_set_id=source_test_set_id,
            skip=skip,
            limit=batch_size,
            sort_by="created_at",
            sort_order="asc",
        )
        if not items:
            break

        for db_test in items:
            if is_topic_marker(db_test.test_metadata):
                counts.skipped += 1
                counts.skipped_test_ids.append(str(db_test.id))
                continue
            fields, stripped = _copy_fields(db_test)
            try:
                with db.begin_nested():
                    write(db_test, fields)
                counts.copied += 1
                counts.skipped_files += stripped
            except SQLAlchemyError:
                logger.warning(
                    "Skipping test %s during copy: write failed", db_test.id, exc_info=True
                )
                counts.skipped += 1
                counts.skipped_test_ids.append(str(db_test.id))

        skip += len(items)
        if skip >= total:
            break

    return counts


def _add_copy(
    db: Session,
    test_set_id: UUID,
    fields: Dict[str, Any],
    topic_id: Optional[UUID],
    organization_id: str,
    user_id: str,
    explorer_row: bool,
) -> models.Test:
    """Create a copied test and put it in ``test_set_id``."""
    fields = dict(fields)
    metadata = fields.pop("test_metadata", None)
    attached = fields.pop("attached_metric_ids", None) or []
    new_test = crud_explorer.create_explorer_test(
        db,
        organization_id=organization_id,
        user_id=user_id,
        topic_id=topic_id,
        fields=fields,
        metadata=metadata,
        explorer_row=explorer_row,
    )
    if attached:
        test_metric_crud.set_attached_metrics(
            db, new_test, attached, user_id, organization_id, skip_missing=True
        )
    create_test_set_associations(
        db=db,
        test_set_id=str(test_set_id),
        test_ids=[str(new_test.id)],
        organization_id=organization_id,
        user_id=user_id,
    )
    return new_test


def import_explorer_test_set_from_source(
    db: Session,
    source_test_set_identifier: str,
    organization_id: str,
    user_id: str,
) -> ImportExplorerTestSetResponse:
    """Create a new explorer test set by copying tests from a regular test set.

    Every test is copied whole; topic markers are skipped and the topic hierarchy is
    rebuilt from the copies' topics. Files on messages aren't copied (``skipped_files``).

    Parameters
    ----------
    db : Session
        Database session
    source_test_set_identifier : str
        UUID, nano_id, or slug of the source test set
    organization_id : str
        Tenant organization id
    user_id : str
        Acting user id

    Returns
    -------
    ImportExplorerTestSetResponse
        The new test set plus the copy counts.

    Raises
    ------
    ValueError
        If the source set is missing, or already configured for Explorer.
    ItemDeletedException
        If source_test_set_identifier resolves to a soft-deleted test set.
    """
    db_source = test_set_crud.resolve_test_set(source_test_set_identifier, db, organization_id)
    if db_source is None:
        raise ValueError("Test set not found with provided identifier")

    if is_explorer_test_set(db_source):
        raise ValueError("Source test set is already configured for Explorer")

    base_name = f"{db_source.name} (Explorer)"
    new_name = crud_explorer.find_unused_test_set_name(db, organization_id, base_name)

    new_set = create_explorer_test_set(
        db=db,
        organization_id=organization_id,
        user_id=user_id,
        name=new_name,
        description=db_source.description,
    )

    # Copy adaptive_settings from source (e.g. default endpoint) if present
    src_attrs = db_source.attributes or {}
    explorer_settings_src = src_attrs.get("adaptive_settings")
    if explorer_settings_src and isinstance(explorer_settings_src, dict):
        crud_explorer.replace_test_set_explorer_settings(
            db, new_set, parse_explorer_adaptive_settings(explorer_settings_src)
        )

    def write(src: models.Test, fields: Dict[str, Any]) -> None:
        topic = topic_path(src)
        if topic:
            # The tree is read from topic markers, so the copy's topic needs them.
            create_topic_node(
                db=db,
                test_set_id=new_set.id,
                organization_id=organization_id,
                user_id=user_id,
                topic=topic,
            )
        _add_copy(db, new_set.id, fields, src.topic_id, organization_id, user_id, True)

    counts = _copy_test_set_tests(db, db_source.id, write)

    crud_explorer.refresh_test_set(db, new_set)
    return ImportExplorerTestSetResponse(
        test_set=new_set,
        imported=counts.copied,
        skipped=counts.skipped,
        skipped_files=counts.skipped_files,
        skipped_test_ids=counts.skipped_test_ids,
    )


def export_regular_test_set_from_explorer(
    db: Session,
    source_test_set_identifier: str,
    organization_id: str,
    user_id: str,
) -> ExportExplorerTestSetResponse:
    """Create a new regular test set by copying tests from an explorer test set.

    Every test is copied whole with its topic; topic markers, results and the session's
    settings stay behind. Files on messages aren't copied (``skipped_files``).

    Parameters
    ----------
    db : Session
        Database session
    source_test_set_identifier : str
        UUID, nano_id, or slug of the explorer source test set
    organization_id : str
        Tenant organization id
    user_id : str
        Acting user id

    Returns
    -------
    ExportExplorerTestSetResponse
        The new test set plus the copy counts.

    Raises
    ------
    ValueError
        If the source set is missing, or is not configured for Explorer.
    ItemDeletedException
        If source_test_set_identifier resolves to a soft-deleted test set.
    """
    db_source = test_set_crud.resolve_test_set(source_test_set_identifier, db, organization_id)
    if db_source is None:
        raise ValueError("Test set not found with provided identifier")

    if not is_explorer_test_set(db_source):
        raise ValueError("Source test set is not configured for Explorer")

    base_name = f"{db_source.name} (Exported)"
    new_name = crud_explorer.find_unused_test_set_name(db, organization_id, base_name)

    test_set_data = schemas.TestSetCreate(
        name=new_name,
        description=db_source.description,
        attributes=None,
    )
    new_set = test_set_crud.create_test_set(
        db=db,
        test_set=test_set_data,
        organization_id=organization_id,
        user_id=user_id,
    )

    def write(src: models.Test, fields: Dict[str, Any]) -> None:
        # explorer_row stays false: the copy goes out to a regular test set.
        _add_copy(db, new_set.id, fields, src.topic_id, organization_id, user_id, False)

    counts = _copy_test_set_tests(db, db_source.id, write)

    crud_explorer.refresh_test_set(db, new_set)
    return ExportExplorerTestSetResponse(
        test_set=new_set,
        exported=counts.copied,
        skipped=counts.skipped,
        skipped_files=counts.skipped_files,
        skipped_test_ids=counts.skipped_test_ids,
    )


def _topic_id_with_markers(
    db: Session, test_set_id: UUID, topic: str, organization_id: str, user_id: str
) -> UUID:
    """The topic row's id, after making sure the topic and its ancestors have markers."""
    create_topic_node(
        db=db,
        test_set_id=test_set_id,
        organization_id=organization_id,
        user_id=user_id,
        topic=topic,
    )
    return get_or_create_topic(
        db=db, name=topic, organization_id=organization_id, user_id=user_id
    ).id


def create_test_node(
    db: Session,
    test_set_id: UUID,
    organization_id: str,
    user_id: str,
    shape: Dict[str, Any],
    topic: str = "",
    project_id: Optional[str] = None,
) -> TestTreeNode:
    """Create a whole test in the session from its shape (messages, simulation, expect, metrics).

    The topic and its ancestors get topic markers first. Raises ``SpecError`` for a shape
    that breaks the spec rules. The new test has no result until it runs.
    """
    fields = dict(shape)
    resolve_spec_fields(db, fields, organization_id, project_id)
    topic_id = (
        _topic_id_with_markers(db, test_set_id, topic, organization_id, user_id) if topic else None
    )
    db_test = _add_copy(db, test_set_id, fields, topic_id, organization_id, user_id, True)
    logger.info(f"Created test node in test_set={test_set_id} topic='{topic}'")
    # Embedding isn't done here: ``EmbeddableMixin.after_insert`` queues it after commit.
    db_test = crud_explorer.get_test_in_test_set(db, test_set_id, db_test.id, organization_id)
    return _db_test_to_node(db_test)


def update_test_node(
    db: Session,
    test_set_id: UUID,
    test_id: UUID,
    organization_id: str,
    user_id: str,
    topic: Optional[str] = None,
) -> Optional[TestTreeNode]:
    """Move a test to another topic, creating its markers. The test itself is edited with
    PUT /tests/{id}. Returns None when the test isn't in the session."""
    db_test = crud_explorer.get_test_in_test_set(db, test_set_id, test_id, organization_id)
    if db_test is None:
        return None
    if topic is not None:
        topic_id = _topic_id_with_markers(db, test_set_id, topic, organization_id, user_id)
        db_test = crud_explorer.move_explorer_test(db, db_test, topic_id)
        logger.info(f"Moved test node {test_id} in test_set={test_set_id} to '{topic}'")
    return test_node(db, db_test)


def delete_test_node(
    db: Session,
    test_set_id: UUID,
    test_id: UUID,
    organization_id: str,
    user_id: str,
) -> bool:
    """Delete a test node from the explorer test tree.

    Removes the test-to-test-set association and soft-deletes the
    underlying Test so the node no longer appears
    in the tree.

    Parameters
    ----------
    db : Session
        Database session
    test_set_id : UUID
        ID of the test set the test belongs to
    test_id : UUID
        ID of the test to delete
    organization_id : str
        Organization ID for tenant isolation
    user_id : str
        User ID for tenant isolation

    Returns
    -------
    bool
        True if the test was found and deleted, False otherwise.
    """
    db_test = crud_explorer.get_test_in_test_set(db, test_set_id, test_id, organization_id)

    if db_test is None:
        return False

    # Detach before deleting: test_crud.delete_test reads the association table to decide
    # which test sets to recalculate, and this one is going away regardless.
    crud_explorer.remove_tests_from_test_set(db, test_set_id, [test_id])

    # Soft-delete the test via the existing CRUD helper
    test_crud.delete_test(
        db=db,
        test_id=test_id,
        organization_id=organization_id,
        user_id=user_id,
    )

    logger.info(f"Deleted test node {test_id} from test_set={test_set_id}")

    return True
