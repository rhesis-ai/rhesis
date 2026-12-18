import logging
from typing import Dict, Iterable, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import EntityType
from rhesis.backend.app.crud import explorer as crud_explorer
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud.annotation import get_annotations_for_entities
from rhesis.backend.app.models.topic import TOPIC_SEPARATOR
from rhesis.backend.app.schemas.explorer import ExplorerResult, TestTreeNode
from rhesis.backend.app.schemas.explorer_metadata import parse_explorer_test_metadata
from rhesis.backend.app.services.explorer.tree import TestTreeData
from rhesis.backend.app.services.metric_results import entries_by_test_result
from rhesis.backend.app.services.test_output import stored_output
from rhesis.backend.app.services.test_spec import first_exchange, stored_spec

logger = logging.getLogger(__name__)


def test_input(test: models.Test) -> str:
    """An Explorer test's input: its one turn's, or "" for a topic marker."""
    return (first_exchange(test.turns)[0] or "").strip()


def _db_test_to_node(db_test: models.Test, result: Optional[ExplorerResult] = None) -> TestTreeNode:
    """A test as a tree node: its topic and spec, or a topic marker with no spec."""
    is_marker = parse_explorer_test_metadata(db_test.test_metadata).is_topic_marker
    topic = getattr(db_test.topic, "name", "") if db_test.topic is not None else ""
    return TestTreeNode(
        id=str(db_test.id),
        topic=topic or "",
        is_topic_marker=is_marker,
        spec=None if is_marker else stored_spec(db_test).model_dump(mode="json", exclude_none=True),
        result=result,
    )


def _result_of(row: models.TestResult, metrics: Dict[str, Dict], annotated: bool) -> ExplorerResult:
    output = stored_output(row.test_output)
    return ExplorerResult(
        id=row.id,
        test_run_id=row.test_run_id,
        status=row.status.name if row.status is not None else "",
        reply=output.last_reply if output else None,
        sent_turns=len(output.sent_turns) if output else 0,
        error=output.error.message if output and output.error else None,
        metrics=metrics,
        annotated=annotated,
    )


def latest_results(db: Session, test_ids: Iterable[UUID]) -> Dict[UUID, ExplorerResult]:
    """Each test's latest result, with its metric entries, in three queries."""
    rows = crud_explorer.latest_test_results(db, list(test_ids))
    if not rows:
        return {}
    ids = [row.id for row in rows]
    metrics = entries_by_test_result(db, ids)
    annotated = get_annotations_for_entities(db, EntityType.TEST_RESULT.value, ids)
    return {
        row.test_id: _result_of(row, metrics.get(row.id, {}), row.id in annotated) for row in rows
    }


def test_node(db: Session, db_test: models.Test) -> TestTreeNode:
    """One test as a tree node, with its latest result."""
    return _db_test_to_node(db_test, latest_results(db, [db_test.id]).get(db_test.id))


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
    with_results: bool = True,
) -> TestTreeData:
    """Every test of the set as a node, with its latest result unless ``with_results`` is off.

    Topic markers are nodes too; the topic tree is read from them.
    """
    db_tests = _get_test_set_tests_from_db(db, test_set_id, organization_id, user_id)
    results = latest_results(db, [t.id for t in db_tests]) if with_results else {}
    nodes = [_db_test_to_node(db_test, results.get(db_test.id)) for db_test in db_tests]

    logger.info(f"Built explorer test tree for test_set={test_set_id} with {len(nodes)} nodes")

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
