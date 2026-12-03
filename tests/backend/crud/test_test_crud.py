"""
🧪 Test CRUD Operations Testing

Comprehensive test suite for test entity CRUD operations.
Tests focus on test management operations while ensuring proper tenant
isolation and data integrity.

Functions tested:
- delete_test: Delete test entities
- update_test: Update test entities and refresh test set attributes

Run with: python -m pytest tests/backend/crud/test_test_crud.py -v
"""

import uuid
from unittest.mock import patch

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import EXPLORER_REQUIREMENT_NAME
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.test import test_test_set_association
from rhesis.backend.app.services import test_set as test_set_service
from rhesis.backend.app.utils.crud_utils import count_items
from tests.backend.fixtures.rls import scope_to_org


@pytest.mark.unit
class TestTestOperations:
    """🧪 Test test operations"""

    def test_delete_test_success(
        self, test_db: Session, db_test_minimal, test_org_id: str, authenticated_user_id: str
    ):
        """Test successful test deletion"""
        # Use existing database fixture for a minimal test entity
        db_test = db_test_minimal
        test_id = db_test.id

        # Test deletion - no mocking needed, test real requirement
        result = test_crud.delete_test(
            db=test_db, test_id=test_id, organization_id=test_org_id, user_id=authenticated_user_id
        )

        # Verify test was deleted
        assert result is not None
        assert result.id == test_id

        # Verify test is deleted from database
        deleted_test = test_db.query(models.Test).filter(models.Test.id == test_id).first()
        assert deleted_test is None

    def test_delete_test_not_found(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        """Test deletion of non-existent test"""
        fake_test_id = uuid.uuid4()

        result = test_crud.delete_test(
            db=test_db,
            test_id=fake_test_id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        # Should return None for non-existent test
        assert result is None

    def test_update_test_refreshes_test_set_attributes_on_requirement_change(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        """Updating test requirement refreshes linked test set denormalized attributes."""
        compliance = models.Requirement(
            name="Compliance",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        robustness = models.Requirement(
            name="Robustness",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add_all([compliance, robustness])
        test_db.flush()

        db_test = models.Test(
            requirement_id=compliance.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_set = models.TestSet(
            name="Linked Attributes Test Set",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add_all([db_test, test_set])
        test_db.flush()

        test_db.execute(
            test_test_set_association.insert().values(
                test_id=db_test.id,
                test_set_id=test_set.id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )
        test_db.flush()

        test_set_service.update_test_set_attributes(
            db=test_db,
            test_set_id=str(test_set.id),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        seeded_test_set = test_set_crud.get_test_set(
            test_db,
            test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        assert seeded_test_set is not None
        assert seeded_test_set.attributes["metadata"]["requirements"] == ["Compliance"]

        result = test_crud.update_test(
            db=test_db,
            test_id=db_test.id,
            test={"requirement_id": robustness.id},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is not None
        assert result.requirement_id == robustness.id

        reloaded_test_set = test_set_crud.get_test_set(
            test_db,
            test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        assert reloaded_test_set is not None
        assert reloaded_test_set.attributes["metadata"]["requirements"] == ["Robustness"]

    def test_update_test_skips_attribute_refresh_for_non_metadata_fields(
        self, test_db: Session, db_test_minimal, test_org_id: str, authenticated_user_id: str
    ):
        """Non-metadata updates should not trigger test set attribute regeneration."""
        with patch(
            "rhesis.backend.app.services.test_set.update_test_set_attributes"
        ) as mock_refresh:
            result = test_crud.update_test(
                db=test_db,
                test_id=db_test_minimal.id,
                test={"language_code": "de"},
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

        assert result is not None
        mock_refresh.assert_not_called()

    def test_update_test_skips_explorer_test_set_attribute_refresh(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        """Explorer test sets keep their own attributes when a linked test changes."""
        compliance = models.Requirement(
            name="Compliance",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        robustness = models.Requirement(
            name="Robustness",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add_all([compliance, robustness])
        test_db.flush()

        db_test = models.Test(
            requirement_id=compliance.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        explorer_test_set = models.TestSet(
            name="Explorer Test Set",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            attributes={"metadata": {"requirements": [EXPLORER_REQUIREMENT_NAME]}},
            explorer_row=True,
        )
        test_db.add_all([db_test, explorer_test_set])
        test_db.flush()

        test_db.execute(
            test_test_set_association.insert().values(
                test_id=db_test.id,
                test_set_id=explorer_test_set.id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )
        test_db.flush()

        test_crud.update_test(
            db=test_db,
            test_id=db_test.id,
            test={"requirement_id": robustness.id},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        reloaded_explorer_test_set = test_set_crud.get_test_set(
            test_db,
            explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        assert reloaded_explorer_test_set is not None
        assert reloaded_explorer_test_set.attributes["metadata"]["requirements"] == [
            EXPLORER_REQUIREMENT_NAME
        ]


@pytest.mark.unit
class TestBulkDeleteTests:
    """🧪 test_crud.bulk_delete_tests"""

    def _make_test(self, test_db, test_org_id, authenticated_user_id, requirement_id, test_set_id):
        db_test = models.Test(
            requirement_id=requirement_id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(db_test)
        test_db.flush()
        test_db.execute(
            test_test_set_association.insert().values(
                test_id=db_test.id,
                test_set_id=test_set_id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )
        test_db.flush()
        return db_test

    def test_recomputes_each_affected_test_set_exactly_once(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        """Deleting several tests spread across 2 test sets recomputes each
        test set's attributes exactly once, not once per deleted test."""
        requirement = models.Requirement(
            name="Compliance", organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(requirement)
        test_db.flush()

        test_set_a = models.TestSet(
            name="Set A", organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_set_b = models.TestSet(
            name="Set B", organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add_all([test_set_a, test_set_b])
        test_db.flush()

        # 2 tests in set A, 1 test in set B
        tests_a = [
            self._make_test(
                test_db, test_org_id, authenticated_user_id, requirement.id, test_set_a.id
            )
            for _ in range(2)
        ]
        test_b = self._make_test(
            test_db, test_org_id, authenticated_user_id, requirement.id, test_set_b.id
        )
        all_ids = [t.id for t in tests_a] + [test_b.id]

        with patch(
            "rhesis.backend.app.services.test_set.update_test_set_attributes"
        ) as mock_refresh:
            result = test_crud.bulk_delete_tests(
                db=test_db,
                test_ids=all_ids,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

        assert set(result["deleted_ids"]) == {str(i) for i in all_ids}
        assert result["not_found_ids"] == []

        # Exactly one recompute call per distinct affected test set, not per test.
        assert mock_refresh.call_count == 2
        recomputed_test_set_ids = {
            call.kwargs["test_set_id"] for call in mock_refresh.call_args_list
        }
        assert recomputed_test_set_ids == {str(test_set_a.id), str(test_set_b.id)}

        for test_id in all_ids:
            deleted_test = test_db.query(models.Test).filter(models.Test.id == test_id).first()
            assert deleted_test is None

    def test_reports_not_found_ids(
        self, test_db: Session, db_test_minimal, test_org_id: str, authenticated_user_id: str
    ):
        """A nonexistent id in the batch is reported back, not silently dropped."""
        fake_id = uuid.uuid4()

        result = test_crud.bulk_delete_tests(
            db=test_db,
            test_ids=[db_test_minimal.id, fake_id],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result["deleted_ids"] == [str(db_test_minimal.id)]
        assert result["not_found_ids"] == [str(fake_id)]

    def test_empty_ids_is_a_noop(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        result = test_crud.bulk_delete_tests(
            db=test_db, test_ids=[], organization_id=test_org_id, user_id=authenticated_user_id
        )
        assert result == {"deleted_ids": [], "not_found_ids": []}

    def test_foreign_org_test_set_is_never_recomputed(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        """🔒 SECURITY: a guessed/foreign test id must not leak its org's test
        set into the recompute set, even though it's reported as not_found.

        The affected-test-sets lookup in bulk_delete_tests is a Core-style
        db.execute(select(...)) query, which the ambient tenant-filter
        listener does not auto-scope -- it must filter by organization_id
        explicitly or a foreign org's test_set_id can leak into the batch.
        """
        other_org_id = str(uuid.uuid4())
        # A blank org GUC makes the organization policy return TRUE for every
        # row, which is what lets a foreign org be inserted at all.
        scope_to_org(test_db, None)
        test_db.add(models.Organization(id=uuid.UUID(other_org_id), name="Other Org"))
        test_db.flush()

        scope_to_org(test_db, test_org_id)
        requirement = models.Requirement(
            name="Compliance", organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(requirement)
        test_db.flush()

        own_test_set = models.TestSet(
            name="Own Set", organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(own_test_set)
        test_db.flush()

        own_test = self._make_test(
            test_db, test_org_id, authenticated_user_id, requirement.id, own_test_set.id
        )
        own_test_set_id = own_test_set.id
        own_test_id = own_test.id

        # The foreign org's rows go in under its own scope.
        scope_to_org(test_db, other_org_id)
        foreign_test_set = models.TestSet(
            name="Foreign Set", organization_id=other_org_id, user_id=authenticated_user_id
        )
        test_db.add(foreign_test_set)
        test_db.flush()

        foreign_test = models.Test(
            requirement_id=requirement.id,
            organization_id=other_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(foreign_test)
        test_db.flush()
        test_db.execute(
            test_test_set_association.insert().values(
                test_id=foreign_test.id,
                test_set_id=foreign_test_set.id,
                organization_id=other_org_id,
                user_id=authenticated_user_id,
            )
        )
        test_db.flush()
        foreign_test_id = foreign_test.id

        # Back to the caller's own org: that is the identity under test.
        scope_to_org(test_db, test_org_id)
        with patch(
            "rhesis.backend.app.services.test_set.update_test_set_attributes"
        ) as mock_refresh:
            result = test_crud.bulk_delete_tests(
                db=test_db,
                test_ids=[own_test_id, foreign_test_id],
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )

        # Foreign test is invisible to this org -- reported not_found, not deleted.
        assert result["deleted_ids"] == [str(own_test_id)]
        assert result["not_found_ids"] == [str(foreign_test_id)]

        # And its test set must never be touched -- only the caller's own set.
        recomputed_test_set_ids = {
            call.kwargs["test_set_id"] for call in mock_refresh.call_args_list
        }
        assert recomputed_test_set_ids == {str(own_test_set_id)}

        # The foreign test/test set must remain untouched in the database.
        scope_to_org(test_db, other_org_id)
        still_there = test_db.query(models.Test).filter(models.Test.id == foreign_test_id).first()
        assert still_there is not None
        assert still_there.deleted_at is None


@pytest.mark.unit
class TestGetTestsExcludesExplorer:
    """test_crud.get_tests must omit explorer tests (general test list API)."""

    def test_get_tests_excludes_explorer_rows(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        regular = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        explorer = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            explorer_row=True,
        )
        test_db.add_all([regular, explorer])
        test_db.commit()

        results = test_crud.get_tests(
            test_db,
            organization_id=str(test_org_id),
            user_id=str(authenticated_user_id),
            limit=100,
        )
        ids = {test.id for test in results}
        assert regular.id in ids
        assert explorer.id not in ids

    def test_count_items_excludes_explorer_rows(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        """X-Total-Count must match the filtered list -- see with_count_header."""
        explorer = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            explorer_row=True,
        )
        test_db.add(explorer)
        test_db.commit()

        counted = count_items(
            test_db,
            models.Test,
            organization_id=str(test_org_id),
            user_id=str(authenticated_user_id),
            exclude_explorer_rows=True,
        )
        total = count_items(
            test_db,
            models.Test,
            organization_id=str(test_org_id),
            user_id=str(authenticated_user_id),
        )
        assert counted == total - 1


# (turns, simulate, is_conversation, has_given_turns)
_SHAPES = {
    "one_sent_turn": ([{"input": "Hi"}], False, False, False),
    "one_turn_with_reply": ([{"input": "Hi", "reply": "Hello"}], False, True, True),
    "two_turns": ([{"input": "Hi"}, {"input": "And?"}], False, True, False),
    "simulate": ([], True, True, False),
    "null_reply": ([{"input": "Hi", "reply": None}], False, False, False),
}


@pytest.mark.unit
class TestConversationExpressions:
    """``Test.is_conversation`` and ``Test.has_given_turns`` read the same in SQL as in Python."""

    @pytest.mark.parametrize("shape", list(_SHAPES))
    def test_sql_agrees_with_python(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str, shape
    ):
        turns, simulate, conversation, given = _SHAPES[shape]
        test = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            turns=turns,
            simulate=simulate,
            goal="Book a flight" if simulate else None,
        )
        test_db.add(test)
        test_db.flush()

        sql = (
            test_db.query(models.Test.is_conversation, models.Test.has_given_turns)
            .filter(models.Test.id == test.id)
            .one()
        )

        assert (test.is_conversation, test.has_given_turns) == (conversation, given)
        assert (bool(sql[0]), bool(sql[1])) == (conversation, given)
