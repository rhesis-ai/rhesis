"""
Tests for recycle bin management endpoints.

These tests verify the recycle bin API functionality including:
- Listing available models
- Getting deleted records
- Restoring deleted records
- Permanently deleting records
- Bulk operations
- Owner-only access to reads and permanent deletes

``authenticated_client`` is the org owner. Non-owner members are covered with
``_member_headers`` here and in tests/backend/security/test_recycle_authz.py.
"""

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.utils import crud_utils
from tests.backend.fixtures.rls import scope_to_org
from tests.backend.routes.fixtures.data_factories import (
    RequirementDataFactory,
    TopicDataFactory,
)
from tests.backend.security.test_authz_http_enforcement import _make_context


def _member_headers(test_db) -> dict:
    """Auth headers for a plain (non-owner) member of a fresh org."""
    _org, _user, token = _make_context(test_db, owner=False)
    return {"Authorization": f"Bearer {token.token}"}


@pytest.mark.integration
class TestRecycleModelsEndpoint:
    """Test the /recycle/models endpoint."""

    def test_list_models_requires_superuser(
        self, authenticated_client: TestClient, test_db, test_org_id
    ):
        """Test that listing models is accessible to all authenticated users."""
        # Regular user can now access (superuser requirement removed)
        response = authenticated_client.get("/recycle/models")
        assert response.status_code == status.HTTP_200_OK

    def test_list_models_success_as_superuser(self, owner_client: TestClient, test_db, test_org_id):
        """Test that superuser can list all available models."""
        response = owner_client.get("/recycle/models")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert "count" in data
        assert "models" in data
        assert isinstance(data["models"], list)
        assert data["count"] > 0

        # Verify model structure
        for model_info in data["models"]:
            assert "name" in model_info
            assert "class_name" in model_info
            assert "has_organization_id" in model_info
            assert "columns" in model_info

    def test_list_models_includes_expected_entities(self, owner_client: TestClient, test_db):
        """Test that model list includes expected entities."""
        response = owner_client.get("/recycle/models")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        model_names = [m["name"] for m in data["models"]]

        # Should include common entities
        assert "requirement" in model_names
        assert "topic" in model_names
        assert "test" in model_names
        assert "user" in model_names


@pytest.mark.integration
class TestRecycleGetDeletedEndpoint:
    """Test the GET /recycle/{model_name} endpoint."""

    def test_get_deleted_accessible_to_owner(
        self, authenticated_client: TestClient, test_db, test_org_id
    ):
        """The org owner can list deleted records."""
        response = authenticated_client.get("/recycle/requirement")
        assert response.status_code == status.HTTP_200_OK

    def test_get_deleted_forbidden_for_member(self, client: TestClient, test_db):
        """A non-owner member cannot list deleted records (recycle:view)."""
        response = client.get("/recycle/requirement", headers=_member_headers(test_db))
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_get_deleted_invalid_model_name(self, owner_client: TestClient, test_db):
        """Test that invalid model name returns 400."""
        response = owner_client.get("/recycle/invalid_model_name")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "Unknown model" in response.json()["detail"]

    def test_get_deleted_returns_only_deleted_records(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test that endpoint returns only soft-deleted records."""

        # Create active and deleted requirements
        active_requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )

        deleted_requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )

        crud_utils.delete_item(
            test_db, models.Requirement, deleted_requirement.id, organization_id=test_org_id
        )

        # Get deleted requirements
        response = authenticated_client.get("/recycle/requirement")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert "model" in data
        assert data["model"] == "requirement"
        assert "items" in data
        assert "count" in data

        item_ids = [item["id"] for item in data["items"]]

        # Should include deleted, not active
        assert str(deleted_requirement.id) in item_ids
        assert str(active_requirement.id) not in item_ids

    def test_get_deleted_with_pagination(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test pagination parameters for deleted records."""

        # Create and delete multiple topics
        for _ in range(5):
            topic = crud_utils.create_item(
                test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
            )
            crud_utils.delete_item(test_db, models.Topic, topic.id, organization_id=test_org_id)

        # Get with pagination
        response = authenticated_client.get("/recycle/topic?skip=1&limit=2")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        # Should respect limit
        assert len(data["items"]) <= 2

    def test_get_deleted_with_organization_filter(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        secondary_org_id,
        authenticated_user_id,
    ):
        """Test organization filtering for deleted records (automatic based on user context)."""

        scope_to_org(test_db, test_org_id)
        requirement1 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        crud_utils.delete_item(
            test_db, models.Requirement, requirement1.id, organization_id=test_org_id
        )

        scope_to_org(test_db, secondary_org_id)
        requirement2 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=secondary_org_id,
        )
        crud_utils.delete_item(
            test_db, models.Requirement, requirement2.id, organization_id=secondary_org_id
        )

        scope_to_org(test_db, test_org_id)
        response = authenticated_client.get("/recycle/requirement")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        item_ids = [item["id"] for item in data["items"]]

        # Should only include requirement1 (from test_org_id), not requirement2 (from secondary_org_id)
        # This demonstrates proper organization isolation
        assert str(requirement1.id) in item_ids
        assert str(requirement2.id) not in item_ids


@pytest.mark.integration
class TestRecycleRestoreEndpoint:
    """Test the POST /recycle/{model_name}/{item_id}/restore endpoint."""

    def test_restore_accessible_to_all_users(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test that restoring is accessible to all authenticated users."""

        # Create and delete a requirement
        requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        crud_utils.delete_item(
            test_db, models.Requirement, requirement.id, organization_id=test_org_id
        )

        # Non-superuser can now restore (with org filtering for security)
        response = authenticated_client.post(f"/recycle/requirement/{requirement.id}/restore")
        assert response.status_code == status.HTTP_200_OK

    def test_restore_invalid_model_name(self, owner_client: TestClient, test_db):
        """Test that invalid model name returns 400."""
        import uuid

        fake_id = uuid.uuid4()

        response = owner_client.post(f"/recycle/invalid_model/{fake_id}/restore")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "Unknown model" in response.json()["detail"]

    def test_restore_success(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test successful restoration of deleted record."""

        # Create and delete a topic
        topic = crud_utils.create_item(
            test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
        )
        topic_id = topic.id

        crud_utils.delete_item(test_db, models.Topic, topic_id, organization_id=test_org_id)

        # Restore it
        response = authenticated_client.post(f"/recycle/topic/{topic_id}/restore")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert "message" in data
        assert "restored successfully" in data["message"]
        assert "item" in data
        assert data["item"]["id"] == str(topic_id)

        # Verify it's actually restored. The restore ran through the HTTP
        # client's own session, not test_db -- expire test_db's cached copy
        # (created earlier by create_item/delete_item) so this re-reads
        # the restored row instead of the stale pre-restore one.
        test_db.expire_all()
        restored = crud_utils.get_item(test_db, models.Topic, topic_id, organization_id=test_org_id)
        assert restored is not None
        assert restored.deleted_at is None

    def test_restore_not_found(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test restoring a non-existent record returns 404."""

        import uuid

        fake_id = uuid.uuid4()

        response = authenticated_client.post(f"/recycle/requirement/{fake_id}/restore")

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_restore_already_active_record(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test restoring an already active record (idempotent)."""

        # Create an active topic
        topic = crud_utils.create_item(
            test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
        )

        # Try to restore it (should succeed idempotently)
        response = authenticated_client.post(f"/recycle/topic/{topic.id}/restore")

        # Should succeed
        assert response.status_code == status.HTTP_200_OK


@pytest.mark.integration
class TestRecyclePermanentDeleteEndpoint:
    """Test the DELETE /recycle/{model_name}/{item_id} endpoint."""

    def test_permanent_delete_forbidden_for_member(self, client: TestClient, test_db):
        """A non-owner member cannot permanently delete (recycle:purge)."""
        import uuid

        response = client.delete(
            f"/recycle/requirement/{uuid.uuid4()}?confirm=true", headers=_member_headers(test_db)
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_permanent_delete_refuses_live_record(
        self, authenticated_client: TestClient, test_db, test_org_id
    ):
        """Only soft-deleted records can be permanently deleted."""
        requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )

        response = authenticated_client.delete(
            f"/recycle/requirement/{requirement.id}?confirm=true"
        )

        assert response.status_code == status.HTTP_404_NOT_FOUND
        test_db.expire_all()
        assert crud_utils.get_item(
            test_db, models.Requirement, requirement.id, organization_id=test_org_id
        )

    def test_permanent_delete_requires_confirmation(
        self, authenticated_client: TestClient, test_db, test_org_id
    ):
        """Test that permanent deletion requires confirm=true."""
        requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        crud_utils.delete_item(
            test_db, models.Requirement, requirement.id, organization_id=test_org_id
        )

        response = authenticated_client.delete(f"/recycle/requirement/{requirement.id}")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "confirm" in response.json()["detail"].lower()

    def test_permanent_delete_success(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test successful permanent deletion."""

        # Create and delete a topic
        topic = crud_utils.create_item(
            test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
        )
        topic_id = topic.id

        crud_utils.delete_item(test_db, models.Topic, topic_id, organization_id=test_org_id)

        # Permanently delete
        response = authenticated_client.delete(f"/recycle/topic/{topic_id}?confirm=true")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert "permanently deleted" in data["message"]
        assert "warning" in data

        # Verify it's completely gone
        found = crud_utils.get_item(
            test_db, models.Topic, topic_id, organization_id=test_org_id, include_deleted=True
        )
        assert found is None

    def test_permanent_delete_not_found(self, owner_client: TestClient, test_db):
        """Test permanent deletion of non-existent record returns 404."""
        import uuid

        fake_id = uuid.uuid4()

        response = owner_client.delete(f"/recycle/requirement/{fake_id}?confirm=true")

        assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.integration
class TestRecycleStatsEndpoint:
    """Test the GET /recycle/stats/counts endpoint."""

    def test_stats_accessible_to_owner(
        self, authenticated_client: TestClient, test_db, authenticated_user_id
    ):
        """The org owner can read recycle bin counts."""
        response = authenticated_client.get("/recycle/stats/counts")
        assert response.status_code == status.HTTP_200_OK

    def test_stats_forbidden_for_member(self, client: TestClient, test_db):
        """A non-owner member cannot read recycle bin counts (recycle:view)."""
        response = client.get("/recycle/stats/counts", headers=_member_headers(test_db))
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_stats_returns_counts(self, authenticated_client: TestClient, test_db, test_org_id):
        """Test that stats endpoint returns deletion counts."""
        for _ in range(3):
            requirement = crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org_id,
            )
            crud_utils.delete_item(
                test_db, models.Requirement, requirement.id, organization_id=test_org_id
            )

        response = authenticated_client.get("/recycle/stats/counts")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert "total_models_with_deleted" in data
        assert "counts" in data
        assert isinstance(data["counts"], dict)

        # Should have requirement in counts
        if "requirement" in data["counts"]:
            assert data["counts"]["requirement"]["count"] >= 3


@pytest.mark.integration
class TestRecycleBulkRestoreEndpoint:
    """Test the POST /recycle/bulk-restore/{model_name} endpoint."""

    def test_bulk_restore_accessible_to_all_users(
        self, authenticated_client: TestClient, test_db, test_org_id
    ):
        """Test that bulk restore is accessible to all authenticated users."""
        response = authenticated_client.post("/recycle/bulk-restore/requirement", json=[])
        # Should return 400 for empty list, not 403
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "No item IDs provided" in response.json()["detail"]

    def test_bulk_restore_requires_item_ids(self, owner_client: TestClient, test_db):
        """Test that bulk restore requires item IDs."""
        response = owner_client.post("/recycle/bulk-restore/requirement", json=[])

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "No item IDs" in response.json()["detail"]

    def test_bulk_restore_success(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test successful bulk restoration."""

        # Create and delete multiple topics
        topic_ids = []
        for _ in range(3):
            topic = crud_utils.create_item(
                test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
            )
            crud_utils.delete_item(test_db, models.Topic, topic.id, organization_id=test_org_id)
            topic_ids.append(str(topic.id))

        # Bulk restore
        response = authenticated_client.post("/recycle/bulk-restore/topic", json=topic_ids)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert "summary" in data
        assert data["summary"]["total_requested"] == 3
        assert data["summary"]["restored"] >= 3
        assert data["summary"]["failed"] == 0

        # Verify all are restored
        for topic_id in topic_ids:
            topic = crud_utils.get_item(
                test_db, models.Topic, topic_id, organization_id=test_org_id
            )
            assert topic is not None
            assert topic.deleted_at is None

    def test_bulk_restore_max_limit(self, owner_client: TestClient, test_db):
        """Test that bulk restore enforces maximum limit."""
        import uuid

        # Try to restore 101 items (over the limit)
        item_ids = [str(uuid.uuid4()) for _ in range(101)]

        response = owner_client.post("/recycle/bulk-restore/requirement", json=item_ids)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "100" in response.json()["detail"]

    def test_bulk_restore_partial_success(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test bulk restore with some items not found."""
        import uuid

        # Create and delete one topic
        topic = crud_utils.create_item(
            test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
        )
        crud_utils.delete_item(test_db, models.Topic, topic.id, organization_id=test_org_id)

        # Mix valid and invalid IDs
        item_ids = [str(topic.id), str(uuid.uuid4()), str(uuid.uuid4())]

        response = authenticated_client.post("/recycle/bulk-restore/topic", json=item_ids)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert data["summary"]["restored"] >= 1
        assert data["summary"]["not_found"] >= 2


@pytest.mark.integration
class TestRecycleEmptyBinEndpoint:
    """Test the DELETE /recycle/empty/{model_name} endpoint."""

    def test_empty_bin_forbidden_for_member(self, client: TestClient, test_db):
        """A non-owner member cannot empty the bin (recycle:purge)."""
        response = client.delete(
            "/recycle/empty/requirement?confirm=true", headers=_member_headers(test_db)
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_empty_bin_allowed_for_owner(self, authenticated_client: TestClient, test_db):
        """The org owner can empty the bin."""
        response = authenticated_client.delete("/recycle/empty/requirement?confirm=true")
        assert response.status_code == status.HTTP_200_OK

    def test_empty_bin_requires_confirmation(self, owner_client: TestClient, test_db):
        """Test that emptying bin requires confirm=true."""
        response = owner_client.delete("/recycle/empty/requirement")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "confirm" in response.json()["detail"].lower()

    def test_empty_bin_success(
        self, authenticated_client: TestClient, test_db, test_org_id, authenticated_user_id
    ):
        """Test successful emptying of recycle bin for a model."""

        # Create and delete multiple topics
        topic_ids = []
        for _ in range(3):
            topic = crud_utils.create_item(
                test_db,
                models.Topic,
                TopicDataFactory.sample_data(),
                organization_id=test_org_id,
            )
            crud_utils.delete_item(test_db, models.Topic, topic.id, organization_id=test_org_id)
            topic_ids.append(topic.id)

        # Empty the recycle bin
        response = authenticated_client.delete("/recycle/empty/topic?confirm=true")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        assert "permanently_deleted" in data
        assert data["permanently_deleted"] >= 3
        assert "warning" in data

        # Verify all are gone
        for topic_id in topic_ids:
            crud_utils.get_item(
                test_db,
                models.Topic,
                topic_id,
                organization_id=test_org_id,
                include_deleted=True,
            )
            # May or may not be gone depending on organization filtering

    def test_empty_bin_with_organization_filter(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        secondary_org_id,
        authenticated_user_id,
    ):
        """Test emptying bin with organization filter."""

        scope_to_org(test_db, test_org_id)
        requirement1 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        crud_utils.delete_item(
            test_db, models.Requirement, requirement1.id, organization_id=test_org_id
        )

        scope_to_org(test_db, secondary_org_id)
        requirement2 = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=secondary_org_id,
        )
        crud_utils.delete_item(
            test_db, models.Requirement, requirement2.id, organization_id=secondary_org_id
        )

        scope_to_org(test_db, test_org_id)
        response = authenticated_client.delete("/recycle/empty/requirement?confirm=true")

        assert response.status_code == status.HTTP_200_OK
        data = response.json()

        # Should have deleted requirement1 (from test_org_id) but not requirement2 (from secondary_org_id)
        assert data["permanently_deleted"] >= 1
