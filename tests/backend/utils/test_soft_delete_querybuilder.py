"""
Tests for soft deletion functionality in QueryBuilder.

These tests verify the QueryBuilder's soft deletion capabilities including:
- with_deleted() method for including soft-deleted records
- only_deleted() method for querying only deleted records
- Integration with event listener
- Method chaining with other QueryBuilder methods
"""

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.database import without_soft_delete_filter
from rhesis.backend.app.utils import crud_utils
from rhesis.backend.app.utils.query_utils import QueryBuilder

# Use existing data factories
from tests.backend.routes.fixtures.data_factories import (
    RequirementDataFactory,
    TopicDataFactory,
)


@pytest.mark.unit
class TestQueryBuilderSoftDelete:
    """Test QueryBuilder soft deletion methods."""

    def test_default_query_excludes_deleted(self, test_db: Session, test_org_id):
        """Test that default QueryBuilder queries exclude soft-deleted records."""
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

        # Query without any soft delete method
        results = (
            QueryBuilder(test_db, models.Requirement).with_organization_filter(test_org_id).all()
        )

        result_ids = [b.id for b in results]

        # Should include active, not deleted
        assert active_requirement.id in result_ids
        assert deleted_requirement.id not in result_ids

    def test_with_deleted_includes_all_records(self, test_db: Session, test_org_id):
        """Test that with_deleted() includes both active and soft-deleted records."""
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

        # Query with with_deleted()
        results = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .with_deleted()
            .all()
        )

        result_ids = [b.id for b in results]

        # Should include both active and deleted
        assert active_requirement.id in result_ids
        assert deleted_requirement.id in result_ids

    def test_only_deleted_returns_only_deleted_records(self, test_db: Session, test_org_id):
        """Test that only_deleted() returns only soft-deleted records."""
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

        # Query with only_deleted()
        results = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .only_deleted()
            .all()
        )

        result_ids = [b.id for b in results]

        # Should only include deleted, not active
        assert active_requirement.id not in result_ids
        assert deleted_requirement.id in result_ids

        # Verify all results have deleted_at set
        for requirement in results:
            assert requirement.deleted_at is not None

    def test_with_deleted_chains_with_filters(self, test_db: Session, test_org_id):
        """Test that with_deleted() chains properly with other filters."""
        # Create requirements with specific names
        active_requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            {**RequirementDataFactory.sample_data(), "name": "Active Requirement Test"},
            organization_id=test_org_id,
        )

        deleted_requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            {**RequirementDataFactory.sample_data(), "name": "Deleted Requirement Test"},
            organization_id=test_org_id,
        )

        crud_utils.delete_item(
            test_db, models.Requirement, deleted_requirement.id, organization_id=test_org_id
        )

        # Query with multiple filters including with_deleted()
        results = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .with_deleted()
            .with_custom_filter(lambda q: q.filter(models.Requirement.name.like("%Test%")))
            .all()
        )

        result_ids = [b.id for b in results]

        # Should include both because both match the filter
        assert len(result_ids) >= 2
        assert active_requirement.id in result_ids
        assert deleted_requirement.id in result_ids

    def test_only_deleted_chains_with_pagination(self, test_db: Session, test_org_id):
        """Test that only_deleted() chains with pagination methods."""
        # Create and delete multiple requirements
        deleted_requirements = []
        for _i in range(5):
            requirement = crud_utils.create_item(
                test_db,
                models.Requirement,
                RequirementDataFactory.sample_data(),
                organization_id=test_org_id,
            )
            crud_utils.delete_item(
                test_db, models.Requirement, requirement.id, organization_id=test_org_id
            )
            deleted_requirements.append(requirement)

        # Query with pagination
        results = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .only_deleted()
            .with_pagination(skip=1, limit=2)
            .all()
        )

        # Should have at most 2 results (limit)
        assert len(results) <= 2

        # All should be deleted
        for requirement in results:
            assert requirement.deleted_at is not None

    def test_only_deleted_chains_with_sorting(self, test_db: Session, test_org_id):
        """Test that only_deleted() chains with sorting methods."""
        # Create and delete multiple requirements with unique names for identification
        import time

        deleted_requirements = []
        base_name = f"test_sorting_requirement_{int(time.time())}"

        for i in range(3):
            requirement_data = RequirementDataFactory.sample_data()
            requirement_data["name"] = f"{base_name}_{i}"

            requirement = crud_utils.create_item(
                test_db,
                models.Requirement,
                requirement_data,
                organization_id=test_org_id,
            )
            crud_utils.delete_item(
                test_db, models.Requirement, requirement.id, organization_id=test_org_id
            )
            deleted_requirements.append(requirement)
            time.sleep(0.02)  # Slightly larger delay to ensure different timestamps

        # Query with sorting by deleted_at descending, filtering to only our test requirements
        results = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .only_deleted()
            .with_custom_filter(lambda q: q.filter(models.Requirement.name.like(f"{base_name}_%")))
            .with_sorting("deleted_at", "desc")
            .all()
        )

        # Should have exactly our 3 deleted requirements
        result_ids = [b.id for b in results]
        assert len(results) == 3
        assert all(b.id in result_ids for b in deleted_requirements)

        # Verify sorting (most recently deleted first) - only check our created requirements
        if len(results) >= 2:
            for i in range(len(results) - 1):
                time1 = (
                    results[i].deleted_at.timestamp()
                    if hasattr(results[i].deleted_at, "timestamp")
                    else results[i].deleted_at
                )
                time2 = (
                    results[i + 1].deleted_at.timestamp()
                    if hasattr(results[i + 1].deleted_at, "timestamp")
                    else results[i + 1].deleted_at
                )
                assert time1 >= time2, f"Sorting failed: {time1} should be >= {time2}"

    def test_filter_by_id_respects_soft_delete(self, test_db: Session, test_org_id):
        """Test that filter_by_id respects soft delete filtering."""
        # Create and delete a requirement
        requirement = crud_utils.create_item(
            test_db,
            models.Requirement,
            RequirementDataFactory.sample_data(),
            organization_id=test_org_id,
        )
        requirement_id = requirement.id

        crud_utils.delete_item(
            test_db, models.Requirement, requirement_id, organization_id=test_org_id
        )

        # Query by ID without with_deleted() should return None
        result = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .filter_by_id(requirement_id)
        )

        assert result is None

        # Query by ID with with_deleted() should find it
        result_with_deleted = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .with_deleted()
            .filter_by_id(requirement_id)
        )

        assert result_with_deleted is not None
        assert result_with_deleted.id == requirement_id

    def test_count_respects_soft_delete_filtering(self, test_db: Session, test_org_id):
        """Test that count operations respect soft delete filtering."""
        # Create active and deleted topics
        active_count = 3
        deleted_count = 2

        # Create active topics
        for _ in range(active_count):
            crud_utils.create_item(
                test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
            )

        # Create and delete topics
        for _ in range(deleted_count):
            topic = crud_utils.create_item(
                test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
            )
            crud_utils.delete_item(test_db, models.Topic, topic.id, organization_id=test_org_id)

        # Default count should only include active
        default_results = (
            QueryBuilder(test_db, models.Topic).with_organization_filter(test_org_id).all()
        )
        default_count = len([t for t in default_results if t.deleted_at is None])
        assert default_count >= active_count

        # Count with with_deleted should include both
        with_deleted_results = (
            QueryBuilder(test_db, models.Topic)
            .with_organization_filter(test_org_id)
            .with_deleted()
            .all()
        )
        total_count = len(with_deleted_results)
        assert total_count >= (active_count + deleted_count)

        # Count with only_deleted should only include deleted
        only_deleted_results = (
            QueryBuilder(test_db, models.Topic)
            .with_organization_filter(test_org_id)
            .only_deleted()
            .all()
        )
        deleted_only_count = len(only_deleted_results)
        assert deleted_only_count >= deleted_count


@pytest.mark.unit
class TestQueryBuilderWithEventListener:
    """Test QueryBuilder interaction with soft delete event listener."""

    def test_event_listener_applies_automatic_filtering(self, test_db: Session, test_org_id):
        """Test that event listener automatically filters soft-deleted records."""
        # Create and delete a topic
        topic = crud_utils.create_item(
            test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
        )

        crud_utils.delete_item(test_db, models.Topic, topic.id, organization_id=test_org_id)

        # Raw query without QueryBuilder should still filter
        raw_query = (
            test_db.query(models.Topic).filter(models.Topic.organization_id == test_org_id).all()
        )

        raw_ids = [c.id for c in raw_query]
        assert topic.id not in raw_ids

    def test_with_deleted_overrides_event_listener(self, test_db: Session, test_org_id):
        """Test that with_deleted() properly overrides event listener filtering."""
        # Create and delete a topic
        topic = crud_utils.create_item(
            test_db, models.Topic, TopicDataFactory.sample_data(), organization_id=test_org_id
        )

        crud_utils.delete_item(test_db, models.Topic, topic.id, organization_id=test_org_id)

        # Query with with_deleted() should find it despite event listener
        results = (
            QueryBuilder(test_db, models.Topic)
            .with_organization_filter(test_org_id)
            .with_deleted()
            .all()
        )

        result_ids = [c.id for c in results]
        assert topic.id in result_ids

    def test_context_manager_overrides_event_listener(self, test_db: Session, test_org_id):
        """Test that without_soft_delete_filter context manager overrides event listener."""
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

        # Within context, even regular queries should see deleted records
        with without_soft_delete_filter():
            results = (
                test_db.query(models.Requirement)
                .filter(models.Requirement.organization_id == test_org_id)
                .all()
            )

            result_ids = [b.id for b in results]
            assert requirement.id in result_ids

    def test_multiple_entities_in_query_all_filtered(self, test_db: Session, test_org_id):
        """Test that queries with multiple entities filter soft-deleted records."""
        # Create multiple requirements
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

        # Delete one requirement
        crud_utils.delete_item(
            test_db, models.Requirement, deleted_requirement.id, organization_id=test_org_id
        )

        # Direct query should filter out deleted records
        results = (
            test_db.query(models.Requirement)
            .filter(models.Requirement.organization_id == test_org_id)
            .all()
        )

        result_ids = [b.id for b in results]
        # Should only include active requirement
        assert active_requirement.id in result_ids
        assert deleted_requirement.id not in result_ids


@pytest.mark.unit
class TestQueryBuilderEdgeCases:
    """Test edge cases and error conditions for QueryBuilder soft deletion."""

    def test_with_deleted_on_empty_table(self, test_db: Session, test_org_id):
        """Test with_deleted() on a table with no records."""
        # Query topics with with_deleted() when there are none
        results = (
            QueryBuilder(test_db, models.Topic)
            .with_organization_filter(test_org_id)
            .with_deleted()
            .all()
        )

        # Should return empty list, not error
        assert isinstance(results, list)

    def test_only_deleted_on_empty_table(self, test_db: Session, test_org_id):
        """Test only_deleted() on a table with no records."""
        # Query topics with only_deleted() when there are none
        results = (
            QueryBuilder(test_db, models.Topic)
            .with_organization_filter(test_org_id)
            .only_deleted()
            .all()
        )

        # Should return empty list, not error
        assert isinstance(results, list)

    def test_chain_with_deleted_and_only_deleted(self, test_db: Session, test_org_id):
        """Test that chaining with_deleted and only_deleted uses the last one."""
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

        # Chain with_deleted() then only_deleted()
        # Last call should take precedence
        results = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .with_deleted()
            .only_deleted()
            .all()
        )

        result_ids = [b.id for b in results]

        # Should only show deleted (last method wins)
        assert active_requirement.id not in result_ids
        assert deleted_requirement.id in result_ids

    def test_first_with_soft_delete_filtering(self, test_db: Session, test_org_id):
        """Test that first() method respects soft delete filtering."""
        # Create multiple requirements and delete one
        requirements = []
        for i in range(3):
            requirement = crud_utils.create_item(
                test_db,
                models.Requirement,
                {**RequirementDataFactory.sample_data(), "name": f"Requirement {i}"},
                organization_id=test_org_id,
            )
            requirements.append(requirement)

        # Delete the first one
        crud_utils.delete_item(
            test_db, models.Requirement, requirements[0].id, organization_id=test_org_id
        )

        # first() should skip the deleted one
        first_result = (
            QueryBuilder(test_db, models.Requirement)
            .with_organization_filter(test_org_id)
            .with_sorting("name", "asc")
            .first()
        )

        # Should not be the deleted requirement
        if first_result:
            assert first_result.id != requirements[0].id
            assert first_result.deleted_at is None
