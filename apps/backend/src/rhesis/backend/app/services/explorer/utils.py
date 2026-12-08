import logging
from typing import List, Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud.annotation import get_annotations_for_tests
from rhesis.backend.app.models.mixins import annotation_entry
from rhesis.backend.app.models.topic import TOPIC_SEPARATOR
from rhesis.backend.app.schemas.explorer import TestTreeNode
from rhesis.backend.app.schemas.explorer_metadata import parse_explorer_test_metadata
from rhesis.backend.app.services.explorer.invocation import NO_OUTPUT
from rhesis.backend.app.services.explorer.labels import effective_label, entity_level
from rhesis.backend.app.services.explorer.tree import TestTreeData
from rhesis.backend.app.services.test_spec import first_exchange

logger = logging.getLogger(__name__)


def test_input(test: models.Test) -> str:
    """An Explorer test's input: its one turn's, or "" for a topic marker."""
    return (first_exchange(test.turns)[0] or "").strip()


def _db_test_to_node(
    db_test: models.Test,
    annotations: Sequence[models.Annotation] = (),
) -> TestTreeNode | None:
    """Convert a backend Test model to a TestTreeNode.

    Maps DB fields to the node format:
    - test.topic.name -> node.topic
    - the first written turn, or the goal -> node.input
    - test.test_metadata -> output, model_score, metrics
    - the test's annotations -> label, labeler, annotations_count, last_annotation

    ``annotations`` is the test's own rows, passed in rather than loaded here so a
    tree of hundreds of nodes costs one query instead of hundreds. Absent, the
    node reads as unlabelled by anyone, which is what a caller with no annotation
    data is entitled to say.

    A test shows its first written turn, or its goal. Returns None for a test with
    neither (topic markers excepted, which have no text).
    """
    meta = parse_explorer_test_metadata(db_test.test_metadata)
    text = db_test.content or ""
    if not meta.is_topic_marker and not text:
        return None

    topic_name = ""
    if db_test.topic:
        topic_name = db_test.topic.name if hasattr(db_test.topic, "name") else ""

    label, labeler = effective_label(meta, annotations)
    labels = entity_level(annotations)
    # A row whose metadata names no labeler came in from another test set.
    if labeler is None:
        labeler = "imported"

    return TestTreeNode(
        id=str(db_test.id),
        topic=topic_name,
        input=text,
        output=meta.output if meta.output is not None else NO_OUTPUT,
        label=label,
        labeler=labeler,
        model_score=meta.model_score,
        metrics=meta.metrics,
        annotations_count=len(labels),
        last_annotation=annotation_entry(labels[0]) if labels else None,
    )


def _get_test_set_tests_from_db(
    db: Session,
    test_set_id: UUID,
    organization_id: str,
    user_id: str,
) -> list[models.Test]:
    """Load all tests for a test set from the database.

    Paginates through all pages since the tree needs the complete set
    and the API enforces a max limit of 100 per page.
    """
    page_size = 100
    skip = 0
    all_tests: list[models.Test] = []

    while True:
        items, _count = test_set_crud.get_test_set_tests(
            db=db,
            test_set_id=test_set_id,
            skip=skip,
            limit=page_size,
            sort_by="created_at",
            sort_order="desc",
        )
        all_tests.extend(items)

        if len(items) < page_size:
            break
        skip += page_size

    return all_tests


def build_test_tree(
    db: Session,
    test_set_id: UUID,
    organization_id: str,
    user_id: str,
) -> TestTreeData:
    """Build a TestTreeData from a test set's tests.

    Loads all tests associated with the test set from the database
    and converts them into TestTreeNode objects.

    Parameters
    ----------
    db : Session
        Database session
    test_set_id : UUID
        ID of the test set to build the tree from
    organization_id : str
        Organization ID for tenant isolation
    user_id : str
        User ID for tenant isolation

    Returns
    -------
    TestTreeData
        The constructed tree data with all nodes
    """
    db_tests = _get_test_set_tests_from_db(db, test_set_id, organization_id, user_id)
    annotations = get_annotations_for_tests(db, [db_test.id for db_test in db_tests])

    nodes = []
    for db_test in db_tests:
        node = _db_test_to_node(db_test, annotations.get(db_test.id, ()))
        if node is not None:
            nodes.append(node)

    logger.info(
        f"Built explorer test tree for test_set={test_set_id} "
        f"with {len(nodes)} nodes from {len(db_tests)} tests"
    )

    return TestTreeData(nodes=nodes)


def _build_eligible_tests(
    tests: List[models.Test],
    test_ids: Optional[List[UUID]] = None,
    topic: Optional[str] = None,
    include_subtopics: bool = True,
) -> List[models.Test]:
    """Filter tests to those eligible for evaluation.

    Excludes topic markers, tests without an input, and applies optional
    test_ids / topic filters (same logic as generate_outputs_for_tests).
    """
    eligible: List[models.Test] = []
    for t in tests:
        meta = parse_explorer_test_metadata(t.test_metadata)
        if meta.is_topic_marker:
            continue
        if not test_input(t):
            continue
        if test_ids is not None and t.id not in test_ids:
            continue
        if topic is not None and topic != "":
            t_topic = (t.topic.name if t.topic and hasattr(t.topic, "name") else "") or ""
            if include_subtopics:
                if t_topic != topic and not t_topic.startswith(topic + TOPIC_SEPARATOR):
                    continue
            else:
                if t_topic != topic:
                    continue
        eligible.append(t)
    return eligible
