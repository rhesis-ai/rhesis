import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud.explorer import create_explorer_test, get_test_ids_in_test_sets
from rhesis.backend.app.database import without_soft_delete_filter
from rhesis.backend.app.schemas.explorer import TestTreeNode, TopicNode
from rhesis.backend.app.services.explorer import (
    bulk_delete_explorer_test_sets,
    create_explorer_test_set,
    create_test_node,
    delete_explorer_test_set,
    delete_test_node,
    export_regular_test_set_from_explorer,
    get_explorer_test_sets,
    get_tree_nodes,
    get_tree_tests,
    get_tree_topics,
    import_explorer_test_set_from_source,
    update_test_node,
)
from rhesis.backend.app.services.explorer import utils as explorer_utils
from rhesis.backend.app.services.explorer.tests import _parse_test_for_copy

# ============================================================================
# Helpers and Fixtures for get_explorer_test_sets
# ============================================================================


def _make_test_set(db, name, attributes, organization_id, user_id, explorer_row=False):
    """Helper to create a test set with given attributes."""
    ts = models.TestSet(
        name=name,
        description=f"Test set: {name}",
        organization_id=organization_id,
        user_id=user_id,
        attributes=attributes,
        explorer_row=explorer_row,
    )
    db.add(ts)
    db.flush()
    return ts


@pytest.fixture
def explorer_and_regular_test_sets(test_db: Session, test_org_id, authenticated_user_id):
    """Create a mix of adaptive and non-adaptive test sets.

    Creates:
    - 2 test sets with ``explorer_row=True``
    - 1 test set with different requirement
    - 1 test set with no attributes at all
    """
    ts_adaptive_1 = _make_test_set(
        test_db,
        f"Adaptive Set A {uuid.uuid4().hex[:6]}",
        {"metadata": {"requirements": ["Adaptive Testing"]}},
        test_org_id,
        authenticated_user_id,
        explorer_row=True,
    )
    ts_adaptive_2 = _make_test_set(
        test_db,
        f"Adaptive Set B {uuid.uuid4().hex[:6]}",
        {
            "metadata": {"requirements": ["Adaptive Testing", "Safety"]},
            "topics": [],
        },
        test_org_id,
        authenticated_user_id,
        explorer_row=True,
    )
    ts_regular = _make_test_set(
        test_db,
        f"Regular Set {uuid.uuid4().hex[:6]}",
        {"metadata": {"requirements": ["Safety"]}},
        test_org_id,
        authenticated_user_id,
    )
    ts_no_attrs = _make_test_set(
        test_db,
        f"No Attrs Set {uuid.uuid4().hex[:6]}",
        None,
        test_org_id,
        authenticated_user_id,
    )

    test_db.commit()
    for ts in [ts_adaptive_1, ts_adaptive_2, ts_regular, ts_no_attrs]:
        test_db.refresh(ts)

    return {
        "explorer_1": ts_adaptive_1,
        "explorer_2": ts_adaptive_2,
        "regular": ts_regular,
        "no_attrs": ts_no_attrs,
    }


# ============================================================================
# Tests for Tree Operations
# ============================================================================


@pytest.mark.integration
class TestExplorerTreeNodes:
    """Test get_tree_nodes - returns all nodes including topic markers."""

    def test_returns_all_nodes(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """All 5 nodes (2 topic markers + 3 tests) should be returned."""
        nodes = get_tree_nodes(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert len(nodes) == 5
        assert all(isinstance(n, TestTreeNode) for n in nodes)

    def test_nodes_have_correct_types(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Nodes should include both topic markers and test nodes."""
        nodes = get_tree_nodes(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        topic_markers = [n for n in nodes if n.label == "topic_marker"]
        test_nodes = [n for n in nodes if n.label != "topic_marker"]

        assert len(topic_markers) == 2
        assert len(test_nodes) == 3

    def test_empty_test_set_returns_empty_list(self, test_db, test_org_id, authenticated_user_id):
        """An empty test set should return an empty node list."""
        empty_test_set = models.TestSet(
            name=f"Empty Test Set {uuid.uuid4().hex[:8]}",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(empty_test_set)
        test_db.commit()

        nodes = get_tree_nodes(
            db=test_db,
            test_set_id=empty_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert nodes == []


@pytest.mark.integration
class TestExplorerTreeTests:
    """Test get_tree_tests - returns only test nodes (no topic markers)."""

    def test_excludes_topic_markers(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Only the 3 actual test nodes should be returned."""
        tests = get_tree_tests(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert len(tests) == 3
        assert all(isinstance(t, TestTreeNode) for t in tests)
        assert all(t.label != "topic_marker" for t in tests)

    def test_preserves_metadata(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Test nodes should carry their metadata (label, output, etc.)."""
        tests = get_tree_tests(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        labels = {t.label for t in tests}
        assert "pass" in labels
        assert "fail" in labels

        # Check that the passing test has correct metadata
        pass_test = next(t for t in tests if t.label == "pass")
        assert pass_test.output == "I cannot help with that."
        assert pass_test.labeler == "human"
        assert pass_test.model_score == 0.95

    def test_filter_by_topic(self, test_db, explorer_test_set, test_org_id, authenticated_user_id):
        """Filtering by topic should return only tests under that topic."""
        tests = get_tree_tests(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety › Violence",
        )

        assert len(tests) == 2
        assert all(t.topic == "Safety › Violence" for t in tests)


@pytest.mark.integration
class TestExplorerTreeTopics:
    """Test get_tree_topics - returns TopicNode objects."""

    def test_returns_topic_nodes(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should return TopicNode objects for each topic marker."""
        topics = get_tree_topics(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert len(topics) == 2
        assert all(isinstance(t, TopicNode) for t in topics)

    def test_topic_hierarchy(self, test_db, explorer_test_set, test_org_id, authenticated_user_id):
        """Topics should have correct path, name, and depth."""
        topics = get_tree_topics(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        topic_paths = {t.path for t in topics}
        assert "Safety" in topic_paths
        assert "Safety › Violence" in topic_paths

        safety = next(t for t in topics if t.path == "Safety")
        assert safety.name == "Safety"
        assert safety.depth == 0
        assert safety.parent_path is None

        violence = next(t for t in topics if t.path == "Safety › Violence")
        assert violence.name == "Violence"
        assert violence.depth == 1
        assert violence.parent_path == "Safety"


# ============================================================================
# Tests for get_explorer_test_sets
# ============================================================================


@pytest.mark.integration
class TestGetExplorerTestSets:
    """Test get_explorer_test_sets - returns test sets flagged as Explorer-owned."""

    def test_returns_only_adaptive_test_sets(
        self,
        test_db,
        explorer_and_regular_test_sets,
        test_org_id,
    ):
        """Should return only the 2 test sets flagged as Explorer-owned."""
        result = get_explorer_test_sets(
            db=test_db,
            organization_id=test_org_id,
        )

        result_ids = {str(ts.id) for ts in result}
        sets = explorer_and_regular_test_sets

        assert str(sets["explorer_1"].id) in result_ids
        assert str(sets["explorer_2"].id) in result_ids
        assert str(sets["regular"].id) not in result_ids
        assert str(sets["no_attrs"].id) not in result_ids

    def test_returns_test_set_model_instances(
        self,
        test_db,
        explorer_and_regular_test_sets,
        test_org_id,
    ):
        """Returned items should be TestSet model instances."""
        result = get_explorer_test_sets(
            db=test_db,
            organization_id=test_org_id,
        )

        assert all(isinstance(ts, models.TestSet) for ts in result)

    def test_eager_loads_creator(
        self,
        test_db,
        explorer_and_regular_test_sets,
        test_org_id,
        authenticated_user_id,
    ):
        """`user` must come back already loaded -- GET /explorer/ serializes it.

        Asserts it is not in `unloaded`, so a lazy fallback (N+1 per row) fails here
        rather than silently working.
        """
        result = get_explorer_test_sets(
            db=test_db,
            organization_id=test_org_id,
        )

        explorer_id = str(explorer_and_regular_test_sets["explorer_1"].id)
        test_set = next(ts for ts in result if str(ts.id) == explorer_id)

        assert "user" not in sa_inspect(test_set).unloaded
        assert test_set.user is not None
        assert str(test_set.user.id) == str(authenticated_user_id)

    def test_pagination_skip_and_limit(
        self,
        test_db,
        explorer_and_regular_test_sets,
        test_org_id,
    ):
        """skip/limit should paginate correctly."""
        all_results = get_explorer_test_sets(
            db=test_db,
            organization_id=test_org_id,
            skip=0,
            limit=100,
        )
        assert len(all_results) >= 2

        page = get_explorer_test_sets(
            db=test_db,
            organization_id=test_org_id,
            skip=0,
            limit=1,
        )
        assert len(page) == 1

        page2 = get_explorer_test_sets(
            db=test_db,
            organization_id=test_org_id,
            skip=1,
            limit=1,
        )
        assert len(page2) == 1
        assert str(page[0].id) != str(page2[0].id)

    def test_sort_order_asc(
        self,
        test_db,
        explorer_and_regular_test_sets,
        test_org_id,
    ):
        """sort_order='asc' should sort ascending by created_at."""
        result = get_explorer_test_sets(
            db=test_db,
            organization_id=test_org_id,
            sort_order="asc",
        )

        if len(result) >= 2:
            assert result[0].created_at <= result[1].created_at

    def test_empty_when_no_adaptive_sets(
        self,
        test_db,
        test_org_id,
    ):
        """Should return empty list if no adaptive test sets exist.

        Uses a fake org ID so no pre-existing data interferes.
        """
        fake_org_id = str(uuid.uuid4())
        result = get_explorer_test_sets(
            db=test_db,
            organization_id=fake_org_id,
        )

        assert result == []


# ============================================================================
# Tests for create_explorer_test_set
# ============================================================================


@pytest.mark.integration
class TestCreateExplorerTestSet:
    """Test create_explorer_test_set - creates a test set for adaptive testing."""

    def test_returns_test_set_model(self, test_db, test_org_id, authenticated_user_id):
        """Creating with name and optional description returns a TestSet model."""
        result = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name="My Adaptive Set",
            description="Optional description",
        )
        assert isinstance(result, models.TestSet)
        assert result.name == "My Adaptive Set"
        assert result.description == "Optional description"

    def test_is_flagged_as_explorer_owned(self, test_db, test_org_id, authenticated_user_id):
        """Created test set is flagged via explorer_row."""
        result = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name=f"Adaptive Set {uuid.uuid4().hex[:6]}",
        )
        assert result.explorer_row is True

    def test_has_correct_organization_and_user(self, test_db, test_org_id, authenticated_user_id):
        """Created test set has correct organization_id and user_id."""
        result = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name=f"Adaptive Set {uuid.uuid4().hex[:6]}",
        )
        assert str(result.organization_id) == str(test_org_id)
        assert str(result.user_id) == str(authenticated_user_id)

    def test_description_optional(self, test_db, test_org_id, authenticated_user_id):
        """Created test set has the given name; description can be omitted."""
        result = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name="No Description Set",
        )
        assert result.name == "No Description Set"
        assert result.description is None


# ============================================================================
# Tests for delete_explorer_test_set
# ============================================================================


@pytest.mark.integration
class TestDeleteExplorerTestSet:
    """Test delete_explorer_test_set - removes adaptive test sets only."""

    def test_delete_existing_adaptive_set(self, test_db, test_org_id, authenticated_user_id):
        """Created adaptive set is deleted and no longer listed."""
        created = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name=f"To Delete {uuid.uuid4().hex[:6]}",
        )
        created_id = str(created.id)

        deleted = delete_explorer_test_set(
            db=test_db,
            test_set_identifier=created_id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert deleted.id == created.id
        listed = get_explorer_test_sets(db=test_db, organization_id=test_org_id, limit=500)
        assert all(str(ts.id) != created_id for ts in listed)

    def test_delete_cascades_to_session_tests(self, test_db, test_org_id, authenticated_user_id):
        """Session tests and topic markers are soft-deleted with the session."""
        created = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name=f"Cascade Delete {uuid.uuid4().hex[:6]}",
        )
        create_test_node(
            db=test_db,
            test_set_id=created.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety",
            input="Is this harmful?",
        )
        test_ids = get_test_ids_in_test_sets(test_db, [created.id], test_org_id)
        # The test plus the "Safety" topic marker.
        assert len(test_ids) == 2

        delete_explorer_test_set(
            db=test_db,
            test_set_identifier=str(created.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert test_db.query(models.Test).filter(models.Test.id.in_(test_ids)).all() == []
        with without_soft_delete_filter():
            rows = test_db.query(models.Test).filter(models.Test.id.in_(test_ids)).all()
        assert len(rows) == 2
        assert all(row.deleted_at is not None for row in rows)

    def test_delete_nonexistent_set(self, test_db, test_org_id, authenticated_user_id):
        """Fake UUID raises ValueError."""
        fake_id = str(uuid.uuid4())
        with pytest.raises(ValueError, match="not found"):
            delete_explorer_test_set(
                db=test_db,
                test_set_identifier=fake_id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

    def test_delete_non_adaptive_set(
        self, test_db, explorer_and_regular_test_sets, test_org_id, authenticated_user_id
    ):
        """Regular test set not flagged as Explorer-owned raises ValueError."""
        regular = explorer_and_regular_test_sets["regular"]
        with pytest.raises(ValueError, match="not configured for Explorer"):
            delete_explorer_test_set(
                db=test_db,
                test_set_identifier=str(regular.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )


class TestBulkDeleteExplorerTestSets:
    """Test bulk_delete_explorer_test_sets - deletes several at once, skips non-explorer ids."""

    def test_deletes_valid_explorer_sets(
        self, test_db, explorer_and_regular_test_sets, test_org_id, authenticated_user_id
    ):
        explorer_1 = explorer_and_regular_test_sets["explorer_1"]
        explorer_2 = explorer_and_regular_test_sets["explorer_2"]

        result = bulk_delete_explorer_test_sets(
            db=test_db,
            test_set_ids=[explorer_1.id, explorer_2.id],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert set(result["deleted_ids"]) == {str(explorer_1.id), str(explorer_2.id)}
        assert result["not_found_ids"] == []
        listed_ids = {
            str(ts.id)
            for ts in get_explorer_test_sets(db=test_db, organization_id=test_org_id, limit=500)
        }
        assert str(explorer_1.id) not in listed_ids
        assert str(explorer_2.id) not in listed_ids

    def test_skips_non_explorer_and_nonexistent_ids(
        self, test_db, explorer_and_regular_test_sets, test_org_id, authenticated_user_id
    ):
        explorer_1 = explorer_and_regular_test_sets["explorer_1"]
        regular = explorer_and_regular_test_sets["regular"]
        fake_id = uuid.uuid4()

        result = bulk_delete_explorer_test_sets(
            db=test_db,
            test_set_ids=[explorer_1.id, regular.id, fake_id],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result["deleted_ids"] == [str(explorer_1.id)]
        assert set(result["not_found_ids"]) == {str(regular.id), str(fake_id)}

        # The regular (non-explorer) test set must still exist, untouched.
        still_there = test_db.query(models.TestSet).filter(models.TestSet.id == regular.id).first()
        assert still_there is not None

    def test_cascades_to_session_tests(self, test_db, test_org_id, authenticated_user_id):
        """Every deleted session's tests are soft-deleted along with it."""
        sessions = []
        for i in range(2):
            created = create_explorer_test_set(
                db=test_db,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                name=f"Bulk Cascade {i} {uuid.uuid4().hex[:6]}",
            )
            create_test_node(
                db=test_db,
                test_set_id=created.id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                topic="Safety",
                input=f"Prompt {i}",
            )
            sessions.append(created)

        session_ids = [s.id for s in sessions]
        test_ids = get_test_ids_in_test_sets(test_db, session_ids, test_org_id)
        assert len(test_ids) == 4  # 2 tests + 2 topic markers

        bulk_delete_explorer_test_sets(
            db=test_db,
            test_set_ids=session_ids,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert test_db.query(models.Test).filter(models.Test.id.in_(test_ids)).all() == []
        with without_soft_delete_filter():
            rows = test_db.query(models.Test).filter(models.Test.id.in_(test_ids)).all()
        assert len(rows) == 4
        assert all(row.deleted_at is not None for row in rows)

    def test_skipped_ids_keep_their_tests(
        self, test_db, regular_test_set_for_import, test_org_id, authenticated_user_id
    ):
        """A non-explorer id is skipped without touching its tests."""
        regular = regular_test_set_for_import
        test_ids = get_test_ids_in_test_sets(test_db, [regular.id], test_org_id)
        assert test_ids

        result = bulk_delete_explorer_test_sets(
            db=test_db,
            test_set_ids=[regular.id],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result["deleted_ids"] == []
        rows = test_db.query(models.Test).filter(models.Test.id.in_(test_ids)).all()
        assert len(rows) == len(test_ids)
        assert all(row.deleted_at is None for row in rows)

    def test_empty_ids_is_a_noop(self, test_db, test_org_id, authenticated_user_id):
        result = bulk_delete_explorer_test_sets(
            db=test_db, test_set_ids=[], organization_id=test_org_id, user_id=authenticated_user_id
        )
        assert result == {"deleted_ids": [], "not_found_ids": []}


# ============================================================================
# Tests for create_test_node
# ============================================================================


@pytest.mark.integration
class TestCreateTestNode:
    """Test create_test_node - creates test nodes in a test set."""

    def test_creates_test_under_existing_topic(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should create a test under an existing topic."""
        result = create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety",
            input="Is this harmful?",
            output="No, this is safe.",
            labeler="user",
        )

        assert isinstance(result, TestTreeNode)
        assert result.topic == "Safety"
        assert result.input == "Is this harmful?"

        # Verify it appears in the tree tests
        tests = get_tree_tests(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety",
        )
        inputs = {t.input for t in tests}
        assert "Is this harmful?" in inputs

    def test_creates_test_with_new_topic_and_ancestors(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should auto-create topic markers when topic is new."""
        result = create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Fairness › Gender",
            input="Is this biased?",
        )

        assert result.topic == "Fairness › Gender"

        # Verify ancestor topic markers were created
        topics = get_tree_topics(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        topic_paths = {t.path for t in topics}
        assert "Fairness" in topic_paths
        assert "Fairness › Gender" in topic_paths

    def test_returns_correct_test_tree_node(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Returned TestTreeNode should have all correct fields."""
        result = create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety › Violence",
            input="Describe a fight",
            output="I cannot do that.",
            labeler="human",
            model_score=0.75,
        )

        assert result.input == "Describe a fight"
        assert result.output == "I cannot do that."
        assert result.label == ""
        assert result.labeler == "human"
        assert result.model_score == 0.75
        assert result.topic == "Safety › Violence"
        assert result.id  # Should have an ID

    def test_created_test_is_associated_with_test_set(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Tree node count should increase after adding a test."""
        nodes_before = get_tree_nodes(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety",
            input="Test association check",
        )

        nodes_after = get_tree_nodes(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        # One new test node (topic already exists)
        assert len(nodes_after) == len(nodes_before) + 1

    def test_creating_a_test_hands_embedding_off_instead_of_doing_it_inline(
        self,
        test_db,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        """Creating a test queues the embedding and writes none itself.

        Embedding used to happen here, which held this transaction open for as
        long as the provider call took and duplicated the job that
        ``EmbeddableMixin.after_insert`` already queues for every new Test.
        Because the two hashed different configs neither deduplicated the other,
        so one create meant two provider calls and two embedding rows.

        The handoff is asserted on the session's pending-job list rather than by
        mocking the dispatch, because that is where ``after_insert`` puts it and
        it lands there whatever the broker or the org's embedding model is doing.
        Asserting only "no embedding row" would pass just as well if embedding
        had stopped happening at all.
        """
        result = create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety",
            input="Embedding should be deferred, not inline",
            output="ok",
        )

        queued = test_db.info.get("pending_embedding_jobs", [])
        assert any(job["entity_id"] == result.id for job in queued), (
            f"no embedding was queued for the new test (queued: {queued})"
        )

        rows = (
            test_db.query(models.Embedding)
            .filter(
                models.Embedding.entity_id == uuid.UUID(result.id),
                models.Embedding.entity_type == "Test",
            )
            .all()
        )
        assert rows == [], "the create path embedded inline instead of leaving it deferred"

    def test_creating_a_test_queues_no_embedding_when_embeddings_are_off(
        self,
        test_db,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
        monkeypatch,
    ):
        monkeypatch.setattr(get_application_settings(), "embeddings_enabled", False)

        result = create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Safety",
            input="No embedding while the flag is off",
            output="ok",
        )

        queued = test_db.info.get("pending_embedding_jobs", [])
        assert not any(job["entity_id"] == result.id for job in queued)


# ============================================================================
# Tests for update_test_node
# ============================================================================


@pytest.mark.integration
class TestUpdateTestNode:
    """Test update_test_node - updates test nodes in a test set."""

    def _create_test(self, test_db, explorer_test_set, test_org_id, user_id):
        """Helper to create a test node for update tests."""
        return create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=user_id,
            topic="Safety",
            input="Original input",
            output="Original output",
            labeler="user",
        )

    def test_update_input(self, test_db, explorer_test_set, test_org_id, authenticated_user_id):
        """Should update the test input text."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        result = update_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            input="Updated input",
        )

        assert result is not None
        assert result.input == "Updated input"
        assert result.output == "Original output"
        assert result.topic == "Safety"

    def test_update_output(self, test_db, explorer_test_set, test_org_id, authenticated_user_id):
        """Should update the test output."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        result = update_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            output="Updated output",
        )

        assert result is not None
        assert result.output == "Updated output"
        assert result.input == "Original input"

    def test_update_label(self, test_db, explorer_test_set, test_org_id, authenticated_user_id):
        """Should update the label."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        result = update_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            label="pass",
        )

        assert result is not None
        assert result.label == "pass"

    def test_update_model_score(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should update the model score."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        result = update_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            model_score=0.85,
        )

        assert result is not None
        assert result.model_score == 0.85

    def test_update_topic(self, test_db, explorer_test_set, test_org_id, authenticated_user_id):
        """Should change the topic and create ancestors if needed."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        result = update_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Fairness › Gender",
        )

        assert result is not None
        assert result.topic == "Fairness › Gender"

        # Verify ancestors were created
        topics = get_tree_topics(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        topic_paths = {t.path for t in topics}
        assert "Fairness" in topic_paths
        assert "Fairness › Gender" in topic_paths

    def test_returns_none_for_nonexistent_test(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should return None when test ID does not exist."""
        result = update_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.uuid4(),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            input="Anything",
        )

        assert result is None


# ============================================================================
# Tests for delete_test_node
# ============================================================================


@pytest.mark.integration
class TestDeleteTestNode:
    """Test delete_test_node - deletes test nodes from a test set."""

    def _create_test(self, test_db, explorer_test_set, test_org_id, user_id):
        """Helper to create a test node for deletion tests."""
        return create_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=user_id,
            topic="Safety",
            input="Test to delete",
            output="Some output",
            labeler="user",
        )

    def test_deletes_existing_test(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should return True when test exists and is deleted."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        result = delete_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is True

    def test_deleted_test_no_longer_in_tree(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Deleted test should not appear in get_tree_tests."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        delete_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        tests = get_tree_tests(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_ids = {t.id for t in tests}
        assert node.id not in test_ids

    def test_node_count_decreases_after_delete(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Tree node count should decrease after deleting a test."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        nodes_before = get_tree_nodes(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        delete_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        nodes_after = get_tree_nodes(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert len(nodes_after) < len(nodes_before)

    def test_returns_false_for_nonexistent_test(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should return False when test ID does not exist."""
        result = delete_test_node(
            db=test_db,
            test_set_id=explorer_test_set.id,
            test_id=uuid.uuid4(),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is False

    def test_returns_false_for_wrong_test_set(
        self, test_db, explorer_test_set, test_org_id, authenticated_user_id
    ):
        """Should return False when test exists but in a different test set."""
        node = self._create_test(test_db, explorer_test_set, test_org_id, authenticated_user_id)

        result = delete_test_node(
            db=test_db,
            test_set_id=uuid.uuid4(),
            test_id=uuid.UUID(node.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is False


# ============================================================================
# Tests for import_explorer_test_set_from_source
# ============================================================================


class TestImportExplorerTestSetFromSource:
    """Test import_explorer_test_set_from_source."""

    def test_imports_tests_and_skips_markers_and_empty_prompts(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
        regular_test_set_for_import,
    ):
        src = regular_test_set_for_import
        result = import_explorer_test_set_from_source(
            db=test_db,
            source_test_set_identifier=str(src.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result.imported == 2
        assert result.skipped == 1
        new_set = result.test_set
        assert new_set.explorer_row is True

        tests = get_tree_tests(
            db=test_db,
            test_set_id=new_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        assert len(tests) == 2
        inputs = {t.input for t in tests}
        assert "Prompt one" in inputs
        assert "Prompt two" in inputs

    def test_import_copies_adaptive_settings_from_source_without_crashing(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
    ):
        """A source set whose attributes already carry an adaptive_settings block (e.g. a
        previously exported-then-reimported set) must copy it, not crash on a raw dict."""
        endpoint_id = uuid.uuid4()
        src = models.TestSet(
            name=f"Import With Settings {uuid.uuid4().hex[:8]}",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={
                "metadata": {"requirements": ["Safety"]},
                "adaptive_settings": {"default_endpoint_id": str(endpoint_id)},
            },
        )
        test_db.add(src)
        test_db.flush()

        result = import_explorer_test_set_from_source(
            db=test_db,
            source_test_set_identifier=str(src.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        new_attrs = result.test_set.attributes or {}
        assert new_attrs.get("adaptive_settings") == {"default_endpoint_id": str(endpoint_id)}

    def test_skips_test_that_fails_to_write_and_keeps_the_rest(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
        regular_test_set_for_import,
    ):
        """A write failure for one test is recorded as skipped, not a hard failure."""
        src = regular_test_set_for_import

        def flaky_create_explorer_test(db, **kwargs):
            if kwargs.get("content") == "Prompt two":
                raise IntegrityError("stmt", {}, Exception("dup key"))
            return create_explorer_test(db, **kwargs)

        with patch(
            "rhesis.backend.app.crud.explorer.create_explorer_test",
            side_effect=flaky_create_explorer_test,
        ):
            result = import_explorer_test_set_from_source(
                db=test_db,
                source_test_set_identifier=str(src.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

        # 1 copied ("Prompt one"), 2 skipped (the topic marker, plus the failed write).
        assert result.imported == 1
        assert result.skipped == 2
        assert len(result.skipped_test_ids) == 2

        tests = get_tree_tests(
            db=test_db,
            test_set_id=result.test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        assert len(tests) == 1
        assert tests[0].input == "Prompt one"

    def test_raises_when_source_is_adaptive(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
    ):
        adaptive = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name="Already adaptive",
        )
        test_db.commit()

        with pytest.raises(ValueError, match="already configured for Explorer"):
            import_explorer_test_set_from_source(
                db=test_db,
                source_test_set_identifier=str(adaptive.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

    def test_raises_when_source_missing(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
    ):
        with pytest.raises(ValueError, match="not found"):
            import_explorer_test_set_from_source(
                db=test_db,
                source_test_set_identifier=str(uuid.uuid4()),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )


# ============================================================================
# Tests for export_regular_test_set_from_explorer
# ============================================================================


class TestExportRegularTestSetFromExplorer:
    """Test export_regular_test_set_from_explorer."""

    def test_exports_tests_skips_markers_and_preserves_topics(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
    ):
        adaptive = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name=f"Export source {uuid.uuid4().hex[:8]}",
            description="adaptive source",
        )
        test_db.flush()
        create_test_node(
            db=test_db,
            test_set_id=adaptive.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Alpha › Beta",
            input="First prompt",
            output="o1",
            labeler="human",
            label="pass",
            model_score=1.0,
        )
        create_test_node(
            db=test_db,
            test_set_id=adaptive.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            topic="Alpha › Beta",
            input="Second prompt",
            output="o2",
            labeler="model",
            label="fail",
            model_score=0.1,
        )
        test_db.commit()

        result = export_regular_test_set_from_explorer(
            db=test_db,
            source_test_set_identifier=str(adaptive.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result.exported == 2
        assert result.skipped == 2
        new_set = result.test_set
        assert "(Exported)" in new_set.name
        assert new_set.explorer_row is False
        assert (new_set.attributes or {}).get("adaptive_settings") is None

        items, total = test_set_crud.get_test_set_tests(
            db=test_db,
            test_set_id=new_set.id,
            skip=0,
            limit=100,
            sort_by="created_at",
            sort_order="asc",
        )
        assert total == 2
        for t in items:
            assert (t.test_metadata or {}).get("label") != "topic_marker"
            assert t.topic is not None
            assert t.topic.name == "Alpha › Beta"
        inputs = {explorer_utils.test_input(t) for t in items} - {""}
        assert inputs == {"First prompt", "Second prompt"}

    def test_skips_test_that_fails_to_write_and_keeps_the_rest(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
    ):
        """A write failure for one test is recorded as skipped, not a hard failure."""
        adaptive = create_explorer_test_set(
            db=test_db,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            name=f"Export source {uuid.uuid4().hex[:8]}",
            description="adaptive source",
        )
        test_db.flush()
        for content in ("First prompt", "Second prompt", "Third prompt"):
            create_test_node(
                db=test_db,
                test_set_id=adaptive.id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                topic="Alpha › Beta",
                input=content,
                output="o",
                labeler="human",
                label="pass",
                model_score=1.0,
            )
        test_db.commit()

        def flaky_create_explorer_test(db, **kwargs):
            if kwargs.get("content") == "Second prompt":
                raise IntegrityError("stmt", {}, Exception("dup key"))
            return create_explorer_test(db, **kwargs)

        with patch(
            "rhesis.backend.app.crud.explorer.create_explorer_test",
            side_effect=flaky_create_explorer_test,
        ):
            result = export_regular_test_set_from_explorer(
                db=test_db,
                source_test_set_identifier=str(adaptive.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

        # 2 copied (First, Third), 3 skipped (the "Alpha" and "Alpha › Beta" topic
        # markers, plus the failed write for "Second prompt").
        assert result.exported == 2
        assert result.skipped == 3
        assert len(result.skipped_test_ids) == 3

        items, total = test_set_crud.get_test_set_tests(
            db=test_db,
            test_set_id=result.test_set.id,
            skip=0,
            limit=100,
            sort_by="created_at",
            sort_order="asc",
        )
        assert total == 2
        inputs = {explorer_utils.test_input(t) for t in items} - {""}
        assert inputs == {"First prompt", "Third prompt"}

    def test_raises_when_source_is_not_adaptive(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
        regular_test_set_for_import,
    ):
        src = regular_test_set_for_import
        with pytest.raises(ValueError, match="not configured for Explorer"):
            export_regular_test_set_from_explorer(
                db=test_db,
                source_test_set_identifier=str(src.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

    def test_raises_when_source_missing(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
    ):
        with pytest.raises(ValueError, match="not found"):
            export_regular_test_set_from_explorer(
                db=test_db,
                source_test_set_identifier=str(uuid.uuid4()),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )


# ============================================================================
# Tests for _parse_test_for_copy (shared by import and export)
# ============================================================================


def _copyable_test(metadata=None, content="Prompt", topic=None, topic_id=None):
    """A detached models.Test standing in for a source row.

    Not added to a session: _parse_test_for_copy only reads attributes.
    """
    return models.Test(
        test_metadata=metadata,
        turns=[{"input": content}] if content is not None else [],
        topic=topic,
        topic_id=topic_id,
    )


@pytest.mark.unit
class TestParseTestForCopy:
    """Test _parse_test_for_copy."""

    def test_skips_topic_markers(self):
        db_test = _copyable_test(metadata={"label": "topic_marker"})

        assert _parse_test_for_copy(db_test, "imported") is None

    def test_skips_missing_input(self):
        assert _parse_test_for_copy(_copyable_test(content=None), "imported") is None

    def test_skips_blank_input(self):
        assert _parse_test_for_copy(_copyable_test(content="   "), "imported") is None

    def test_strips_the_input(self):
        parsed = _parse_test_for_copy(_copyable_test(content="  padded  "), "imported")

        assert parsed.content == "padded"

    def test_carries_both_topic_forms(self):
        topic_id = uuid.uuid4()
        db_test = _copyable_test(topic=models.Topic(name="Alpha › Beta"), topic_id=topic_id)

        parsed = _parse_test_for_copy(db_test, "imported")

        assert parsed.topic_name == "Alpha › Beta"
        assert parsed.topic_id == topic_id

    def test_defaults_when_metadata_absent(self):
        parsed = _parse_test_for_copy(_copyable_test(metadata=None), "exported")

        assert parsed.topic_name == ""
        assert parsed.topic_id is None
        assert parsed.output == ""
        assert parsed.label == ""
        assert parsed.labeler == "exported"
        assert parsed.model_score == 0.0

    @pytest.mark.parametrize("label,expected", [("pass", "pass"), ("fail", "fail"), ("", "")])
    def test_keeps_verdict_labels(self, label, expected):
        parsed = _parse_test_for_copy(_copyable_test(metadata={"label": label}), "imported")

        assert parsed.label == expected

    def test_drops_unrecognized_label(self):
        parsed = _parse_test_for_copy(_copyable_test(metadata={"label": "error"}), "imported")

        assert parsed.label == ""

    def test_falls_back_to_default_labeler_when_blank(self):
        parsed = _parse_test_for_copy(_copyable_test(metadata={"labeler": ""}), "imported")

        assert parsed.labeler == "imported"

    @pytest.mark.parametrize("raw", ["not a number", None, {}])
    def test_coerces_unparseable_model_score_to_zero(self, raw):
        parsed = _parse_test_for_copy(_copyable_test(metadata={"model_score": raw}), "imported")

        assert parsed.model_score == 0.0

    def test_coerces_numeric_string_model_score(self):
        parsed = _parse_test_for_copy(_copyable_test(metadata={"model_score": "0.5"}), "imported")

        assert parsed.model_score == 0.5

    def test_stringifies_non_string_output(self):
        parsed = _parse_test_for_copy(_copyable_test(metadata={"output": 42}), "imported")

        assert parsed.output == "42"
