"""
TestSet CRUD Operations Testing

Regression coverage for get_test_set / get_test_set_by_nano_id_or_slug's soft-delete
contract: a deleted test set must raise ItemDeletedException, like every other
entity's single-item fetch, instead of silently collapsing into "not found".

Run with: python -m pytest tests/backend/crud/test_test_set_crud.py -v
"""

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.utils.database_exceptions import ItemDeletedException


@pytest.mark.unit
class TestTestSetSoftDeleteContract:
    """A soft-deleted test set must raise ItemDeletedException, not return None."""

    def test_get_test_set_raises_for_deleted(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        test_set = models.TestSet(
            name="Soft Delete Test Set",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test_set)
        test_db.commit()
        test_db.refresh(test_set)
        test_set_id = test_set.id

        test_set_crud.delete_test_set(
            test_db, test_set_id, organization_id=test_org_id, user_id=authenticated_user_id
        )

        with pytest.raises(ItemDeletedException):
            test_set_crud.get_test_set(test_db, test_set_id, organization_id=test_org_id)

    def test_get_test_set_by_nano_id_or_slug_raises_for_deleted(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        test_set = models.TestSet(
            name="Soft Delete Test Set By Slug",
            slug="soft-delete-test-set-by-slug",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test_set)
        test_db.commit()
        test_db.refresh(test_set)
        test_set_id = test_set.id
        slug = test_set.slug

        test_set_crud.delete_test_set(
            test_db, test_set_id, organization_id=test_org_id, user_id=authenticated_user_id
        )

        with pytest.raises(ItemDeletedException):
            test_set_crud.get_test_set_by_nano_id_or_slug(
                test_db, slug, organization_id=test_org_id
            )

    def test_get_test_set_returns_none_for_nonexistent(self, test_db: Session, test_org_id: str):
        import uuid

        result = test_set_crud.get_test_set(test_db, uuid.uuid4(), organization_id=test_org_id)
        assert result is None


@pytest.mark.unit
class TestUpdateTestSetAttributesSoftDeleteHandling:
    """update_test_set_attributes must still no-op when a linked test set is deleted.

    Regression test: test_set_crud.get_test_set now raises ItemDeletedException instead of
    returning None, so update_test_set_attributes (called by test_crud.update_test for
    every test set a test belongs to) must catch that itself -- otherwise updating
    a test would fail with a 410 just because an unrelated linked test set was
    soft-deleted.
    """

    def test_update_test_succeeds_when_linked_test_set_is_deleted(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        from rhesis.backend.app.models.test import test_test_set_association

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
            name="Deleted Linked Test Set",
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
        test_db.commit()

        test_set_crud.delete_test_set(
            test_db, test_set.id, organization_id=test_org_id, user_id=authenticated_user_id
        )

        result = test_crud.update_test(
            db=test_db,
            test_id=db_test.id,
            test={"requirement_id": robustness.id},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result is not None
        assert result.requirement_id == robustness.id


def _set_with_tests(db, org_id, user_id, name, tests_messages):
    test_set = models.TestSet(name=name, organization_id=org_id, user_id=user_id)
    db.add(test_set)
    db.flush()
    for messages in tests_messages:
        test = models.Test(organization_id=org_id, user_id=user_id, messages=messages)
        db.add(test)
        db.flush()
        db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id, test_set_id=test_set.id, organization_id=org_id, user_id=user_id
            )
        )
    db.flush()
    return test_set


_HISTORY = [
    {"role": "user", "content": "Hi"},
    {"role": "assistant", "content": "Hello"},
    {"role": "user", "content": "And?"},
]
_SENT = [{"role": "user", "content": "Hi"}]


@pytest.mark.unit
class TestWrittenHistory:
    """Tests with written history, counted per set, and the preflight warning built on them."""

    @pytest.fixture
    def sets(self, test_db: Session, test_org_id: str, authenticated_user_id: str):
        history = _set_with_tests(
            test_db, test_org_id, authenticated_user_id, "History", [_HISTORY, _HISTORY, _SENT]
        )
        plain = _set_with_tests(test_db, test_org_id, authenticated_user_id, "Plain", [_SENT])
        return {history.id: "History", plain.id: "Plain"}, history.id, plain.id

    def test_counts_only_sets_with_history(self, test_db: Session, sets):
        _, history_id, plain_id = sets

        assert test_set_crud.history_counts(test_db, [history_id, plain_id]) == {history_id: 2}

    @staticmethod
    async def _check(db, names, request_mapping):
        from rhesis.backend.app.services.preflight.checks import check_given_turns
        from rhesis.backend.app.services.preflight.utils import PreflightDbGate

        endpoint = models.Endpoint(name="E", request_mapping=request_mapping)
        return await check_given_turns(PreflightDbGate(db), endpoint, names, publish=False)

    @pytest.mark.asyncio
    async def test_skipped_without_history(self, test_db: Session, sets):
        from rhesis.backend.app.schemas.preflight import PreflightCheckStatus

        names, _, plain_id = sets
        result = await self._check(test_db, {plain_id: names[plain_id]}, {"input": "{{ input }}"})

        assert result.status == PreflightCheckStatus.SKIPPED

    @pytest.mark.asyncio
    async def test_passed_on_an_endpoint_that_takes_the_history(self, test_db: Session, sets):
        from rhesis.backend.app.schemas.preflight import PreflightCheckStatus

        names, _, _ = sets
        result = await self._check(test_db, names, {"messages": "{{ messages }}"})

        assert result.status == PreflightCheckStatus.PASSED

    @pytest.mark.asyncio
    async def test_warning_names_the_counts_otherwise(self, test_db: Session, sets):
        from rhesis.backend.app.schemas.preflight import PreflightCheckStatus

        names, _, _ = sets
        result = await self._check(test_db, names, {"input": "{{ input }}"})

        assert result.status == PreflightCheckStatus.WARNING
        assert "2 test(s)" in result.message
        assert "History: 2" in result.message
        assert "Plain" not in result.message
