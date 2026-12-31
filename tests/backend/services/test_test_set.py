"""
Tests for test_set service functions.

These tests verify the current requirement of functions before they are refactored
to use the new direct parameter passing approach.
"""

import uuid
from unittest.mock import MagicMock, patch

import pytest
from faker import Faker
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import (
    EXPLORER_REQUIREMENT_NAME,
)
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.services import test_set as test_set_service
from tests.backend.fixtures.rls import scope_to_project

# Use existing data factories from the established pattern

fake = Faker()


# Use existing data factories instead of custom ones
def create_test_set_data(**overrides):
    """Create test set data using established patterns."""
    data = {"name": fake.catch_phrase() + " Test Set", "description": fake.text(max_nb_chars=200)}
    data.update(overrides)
    return data


def create_test_data(**overrides):
    """Create test data using established patterns."""
    data = {"messages": [{"role": "user", "content": fake.sentence()}]}
    data.update(overrides)
    return data


def create_endpoint_data(**overrides):
    """Create endpoint data using established patterns."""
    data = {
        "name": fake.catch_phrase() + " Endpoint",
        "url": fake.url() + "/api/test",
        "method": fake.random_element(elements=("GET", "POST", "PUT", "DELETE")),
        "connection_type": "REST",
        "request_headers": {},
        "environment": fake.random_element(elements=("development", "staging", "production")),
    }
    data.update(overrides)
    return data


@pytest.mark.unit
class TestTestSetAssociations:
    """Test test set association operations."""

    def test_create_test_set_associations_success(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test successful creation of test set associations."""
        # Create test set
        test_set_data = create_test_set_data()
        test_set = models.TestSet(
            **test_set_data, organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(test_set)
        test_db.commit()

        # Create tests
        test_data_1 = create_test_data()
        test_data_2 = create_test_data()

        test1 = models.Test(
            **test_data_1, organization_id=test_org_id, user_id=authenticated_user_id
        )
        test2 = models.Test(
            **test_data_2, organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add_all([test1, test2])
        test_db.commit()

        test_ids = [str(test1.id), str(test2.id)]

        # Mock the bulk_create_test_set_associations function
        with patch(
            "rhesis.backend.app.services.test_set.bulk_create_test_set_associations"
        ) as mock_bulk_create:
            mock_bulk_create.return_value = {
                "success": True,
                "total_tests": 2,
                "new_associations": 2,
                "existing_associations": 0,
                "invalid_associations": 0,
            }

            # Mock the generate_test_set_attributes function
            with patch(
                "rhesis.backend.app.services.test_set.generate_test_set_attributes"
            ) as mock_generate_attrs:
                mock_generate_attrs.return_value = {"updated": True}

                # Call the function
                result = test_set_service.create_test_set_associations(
                    db=test_db,
                    test_set_id=str(test_set.id),
                    test_ids=test_ids,
                    organization_id=test_org_id,
                    user_id=authenticated_user_id,
                )

                # Verify result
                assert result["success"] is True
                assert result["total_tests"] == 2
                assert result["new_associations"] == 2

                # Verify bulk_create_test_set_associations was called
                mock_bulk_create.assert_called_once_with(
                    db=test_db,
                    test_ids=test_ids,
                    test_set_id=str(test_set.id),
                    organization_id=test_org_id,
                    user_id=authenticated_user_id,
                )

                # Verify attributes were updated
                mock_generate_attrs.assert_called_once()

    def test_create_test_set_associations_test_set_not_found(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test create_test_set_associations with non-existent test set."""
        non_existent_id = str(uuid.uuid4())
        test_ids = [str(uuid.uuid4())]

        result = test_set_service.create_test_set_associations(
            db=test_db,
            test_set_id=non_existent_id,
            test_ids=test_ids,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result["success"] is False
        assert result["total_tests"] == 0
        assert "not found" in result["message"]

    def test_create_test_set_associations_no_new_associations(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test create_test_set_associations when no new associations are created."""
        # Create test set
        test_set_data = create_test_set_data()
        test_set = models.TestSet(
            **test_set_data, organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(test_set)
        test_db.commit()

        test_ids = [str(uuid.uuid4())]

        # Mock the bulk_create_test_set_associations function to return no new associations
        with patch(
            "rhesis.backend.app.services.test_set.bulk_create_test_set_associations"
        ) as mock_bulk_create:
            mock_bulk_create.return_value = {
                "success": True,
                "total_tests": 1,
                "new_associations": 0,
                "existing_associations": 1,
                "invalid_associations": 0,
            }

            # Mock the generate_test_set_attributes function
            with patch(
                "rhesis.backend.app.services.test_set.generate_test_set_attributes"
            ) as mock_generate_attrs:
                # Call the function
                result = test_set_service.create_test_set_associations(
                    db=test_db,
                    test_set_id=str(test_set.id),
                    test_ids=test_ids,
                    organization_id=test_org_id,
                    user_id=authenticated_user_id,
                )

                # Verify result
                assert result["success"] is True
                assert result["new_associations"] == 0

                # Verify attributes were NOT updated (no new associations)
                mock_generate_attrs.assert_not_called()


@pytest.mark.unit
class TestTestSetExecution:
    """Test test set execution operations."""

    def test_execute_test_set_on_endpoint_success(
        self, test_db: Session, authenticated_user_id, test_org_id, db_user, test_organization
    ):
        """Test successful test set execution on endpoint."""
        # Create test set
        test_set_data = create_test_set_data()
        test_set = models.TestSet(
            **test_set_data, organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(test_set)
        test_db.commit()
        # Set metrics to empty list to prevent lazy loading (table may not exist in test DB)
        test_set.metrics = []

        # Create a project first (required for endpoint.project_id FK)
        project = models.Project(
            name="Test Set Project",
            organization_id=test_organization.id,
            user_id=db_user.id,
        )
        test_db.add(project)
        test_db.commit()
        test_db.refresh(project)
        # Endpoint is project-scoped; project_isolation checks INSERT
        # RETURNING against its USING clause.
        scope_to_project(test_db, project.id)

        # Create endpoint
        endpoint_data = create_endpoint_data()
        endpoint = models.Endpoint(
            **endpoint_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            project_id=project.id,
        )
        test_db.add(endpoint)
        test_db.commit()

        # User already exists from authenticated_user_id fixture - get it from DB
        user = test_db.query(models.User).filter(models.User.id == authenticated_user_id).first()

        # Mock all the dependencies
        with (
            patch("rhesis.backend.app.crud.test_set.resolve_test_set") as mock_resolve_test_set,
            patch("rhesis.backend.app.crud.endpoint.get_endpoint") as mock_get_endpoint,
            patch(
                "rhesis.backend.app.services.test_set._validate_user_access"
            ) as mock_validate_access,
            patch(
                "rhesis.backend.app.services.test_set.count_test_set_tests",
                return_value=1,
            ),
            patch("rhesis.backend.app.services.test_run_launch.start_run") as mock_start,
        ):
            # Setup mocks
            mock_resolve_test_set.return_value = test_set
            mock_get_endpoint.return_value = endpoint
            mock_validate_access.return_value = None  # No exception means validation passed
            mock_task = MagicMock()
            mock_task.id = "task_id_123"
            mock_run = MagicMock(id="test_run_id_123")
            mock_run.name = "witty-otter"
            mock_start.return_value = (mock_task, mock_run)

            # Call the function
            result = test_set_service.execute_test_set_on_endpoint(
                db=test_db,
                test_set_identifier=str(test_set.id),
                endpoint_id=endpoint.id,
                current_user=user,
                execution_options={"param": "value"},
            )

            # Verify result
            assert result["status"] == "submitted"
            assert result["test_set_id"] == str(test_set.id)
            assert result["test_set_name"] == test_set.name
            assert result["endpoint_id"] == str(endpoint.id)
            assert result["endpoint_name"] == endpoint.name
            assert "test_configuration_id" not in result
            assert result["test_run_id"] == "test_run_id_123"
            # The run's name travels with the id so callers can name the new run
            # without a follow-up get_test_run.
            assert result["test_run_name"] == "witty-otter"
            assert result["task_id"] == "task_id_123"

            # Verify all mocks were called
            # The function uses current_user.organization_id, not the passed-in test_org_id
            mock_resolve_test_set.assert_called_once_with(
                str(test_set.id), test_db, organization_id=str(user.organization_id)
            )
            mock_get_endpoint.assert_called_once_with(
                test_db,
                endpoint_id=endpoint.id,
                organization_id=str(user.organization_id),
                user_id=str(user.id),
            )
            mock_validate_access.assert_called_once_with(user, test_set, endpoint)
            mock_start.assert_called_once_with(
                test_db,
                user,
                check_quota=False,
                test_set=test_set,
                endpoint_id=endpoint.id,
                run_config={"param": "value", "metrics_source": "requirement"},
            )

    def test_execute_test_set_on_endpoint_test_set_not_found(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test execute_test_set_on_endpoint with non-existent test set."""
        non_existent_id = str(uuid.uuid4())
        endpoint_id = uuid.uuid4()

        # User already exists from authenticated_user_id fixture - get it from DB
        user = test_db.query(models.User).filter(models.User.id == authenticated_user_id).first()

        # Mock test_set_crud.resolve_test_set to return None
        with patch("rhesis.backend.app.crud.test_set.resolve_test_set") as mock_resolve_test_set:
            mock_resolve_test_set.return_value = None

            # Call the function and expect ValueError
            with pytest.raises(ValueError, match="Test Set not found"):
                test_set_service.execute_test_set_on_endpoint(
                    db=test_db,
                    test_set_identifier=non_existent_id,
                    endpoint_id=endpoint_id,
                    current_user=user,
                )

    def test_execute_test_set_on_endpoint_endpoint_not_found(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test execute_test_set_on_endpoint with non-existent endpoint."""
        # Create test set
        test_set_data = create_test_set_data()
        test_set = models.TestSet(
            **test_set_data, organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(test_set)
        test_db.commit()

        # User already exists from authenticated_user_id fixture - get it from DB
        user = test_db.query(models.User).filter(models.User.id == authenticated_user_id).first()

        non_existent_endpoint_id = uuid.uuid4()

        # Mock dependencies
        with (
            patch("rhesis.backend.app.crud.test_set.resolve_test_set") as mock_resolve_test_set,
            patch("rhesis.backend.app.crud.endpoint.get_endpoint") as mock_get_endpoint,
        ):
            mock_resolve_test_set.return_value = test_set
            mock_get_endpoint.return_value = None

            # Call the function and expect ValueError
            with pytest.raises(ValueError, match="Endpoint not found"):
                test_set_service.execute_test_set_on_endpoint(
                    db=test_db,
                    test_set_identifier=str(test_set.id),
                    endpoint_id=non_existent_endpoint_id,
                    current_user=user,
                )

    def test_execute_test_set_on_endpoint_missing_endpoint_id(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test execute_test_set_on_endpoint with missing endpoint_id."""
        # User already exists from authenticated_user_id fixture - get it from DB
        user = test_db.query(models.User).filter(models.User.id == authenticated_user_id).first()

        # Call the function with None endpoint_id and expect ValueError
        with pytest.raises(ValueError, match="endpoint_id is required"):
            test_set_service.execute_test_set_on_endpoint(
                db=test_db, test_set_identifier="test_set_id", endpoint_id=None, current_user=user
            )

    def test_count_test_set_tests_excludes_soft_deleted_tests(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Stale associations to soft-deleted tests do not make a test set executable."""
        test_set = models.TestSet(
            **create_test_set_data(),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test = models.Test(
            **create_test_data(),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add_all([test_set, test])
        test_db.flush()
        test_db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id,
                test_set_id=test_set.id,
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )
        test_db.commit()

        assert test_set_service.count_test_set_tests(test_db, test_set.id) == 1

        test.soft_delete()
        test_db.commit()

        assert test_set_service.count_test_set_tests(test_db, test_set.id) == 0

    def test_execute_test_set_on_endpoint_empty_test_set(
        self, test_db: Session, authenticated_user_id, test_org_id, db_user, test_organization
    ):
        """Empty test sets are rejected before configuration or task submission."""
        test_set = models.TestSet(
            **create_test_set_data(),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test_set)
        test_db.commit()

        project = models.Project(
            name="Empty Test Set Project",
            organization_id=test_organization.id,
            user_id=db_user.id,
        )
        test_db.add(project)
        test_db.commit()
        test_db.refresh(project)
        # Endpoint is project-scoped; project_isolation checks INSERT
        # RETURNING against its USING clause.
        scope_to_project(test_db, project.id)

        endpoint = models.Endpoint(
            **create_endpoint_data(),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            project_id=project.id,
        )
        test_db.add(endpoint)
        test_db.commit()

        user = test_db.query(models.User).filter(models.User.id == authenticated_user_id).first()

        with (
            patch("rhesis.backend.app.crud.test_set.resolve_test_set", return_value=test_set),
            patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint),
            patch(
                "rhesis.backend.app.services.test_set._validate_user_access",
                return_value=None,
            ),
            patch("rhesis.backend.app.services.test_run_launch.start_run") as mock_start,
        ):
            with pytest.raises(ValueError, match="Cannot execute test set with 0 tests"):
                test_set_service.execute_test_set_on_endpoint(
                    db=test_db,
                    test_set_identifier=str(test_set.id),
                    endpoint_id=endpoint.id,
                    current_user=user,
                )

            mock_start.assert_not_called()

    def test_execute_test_set_on_endpoint_empty_returns_http_400(self):
        """Empty-test ValueError is converted to HTTP 400 by handle_execution_error."""
        from rhesis.backend.app.utils.execution_validation import handle_execution_error

        error = ValueError(
            "Cannot execute test set with 0 tests. Please add tests before executing."
        )
        result = handle_execution_error(error, operation="execute test set")

        assert result.status_code == 400
        assert "cannot execute test set with 0 tests" in str(result.detail).lower()

    def test_execute_test_set_on_endpoint_with_metrics(
        self, test_db: Session, authenticated_user_id, test_org_id, db_user, test_organization
    ):
        """Test test set execution with execution-time metrics."""
        # Create test set
        test_set_data = create_test_set_data()
        test_set = models.TestSet(
            **test_set_data, organization_id=test_org_id, user_id=authenticated_user_id
        )
        test_db.add(test_set)
        test_db.commit()

        # Create a project first (required for endpoint.project_id FK)
        project = models.Project(
            name="Test Set Project with Metrics",
            organization_id=test_organization.id,
            user_id=db_user.id,
        )
        test_db.add(project)
        test_db.commit()
        test_db.refresh(project)
        # Endpoint is project-scoped; project_isolation checks INSERT
        # RETURNING against its USING clause.
        scope_to_project(test_db, project.id)

        # Create endpoint
        endpoint_data = create_endpoint_data()
        endpoint = models.Endpoint(
            **endpoint_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            project_id=project.id,
        )
        test_db.add(endpoint)
        test_db.commit()

        # User already exists from authenticated_user_id fixture - get it from DB
        user = test_db.query(models.User).filter(models.User.id == authenticated_user_id).first()

        # Define execution-time metrics
        metrics = [
            {"id": str(uuid.uuid4()), "name": "Execution Metric 1", "scope": ["Single-Turn"]},
            {"id": str(uuid.uuid4()), "name": "Execution Metric 2", "scope": ["Single-Turn"]},
        ]

        # Mock all the dependencies
        with (
            patch("rhesis.backend.app.crud.test_set.resolve_test_set") as mock_resolve_test_set,
            patch("rhesis.backend.app.crud.endpoint.get_endpoint") as mock_get_endpoint,
            patch(
                "rhesis.backend.app.services.test_set._validate_user_access"
            ) as mock_validate_access,
            patch(
                "rhesis.backend.app.services.test_set.count_test_set_tests",
                return_value=1,
            ),
            patch("rhesis.backend.app.services.test_run_launch.start_run") as mock_start,
        ):
            # Setup mocks
            mock_resolve_test_set.return_value = test_set
            mock_get_endpoint.return_value = endpoint
            mock_validate_access.return_value = None
            mock_task = MagicMock()
            mock_task.id = "task_id_123"
            mock_run = MagicMock(id="test_run_id_123")
            mock_run.name = "witty-otter"
            mock_start.return_value = (mock_task, mock_run)

            # Call the function with metrics
            result = test_set_service.execute_test_set_on_endpoint(
                db=test_db,
                test_set_identifier=str(test_set.id),
                endpoint_id=endpoint.id,
                current_user=user,
                execution_options={"execution_mode": "Parallel"},
                metrics=metrics,
            )

            assert result["status"] == "submitted"
            run_config = mock_start.call_args.kwargs["run_config"]
            assert run_config["metrics"] == metrics
            assert run_config["metrics_source"] == "execution_time"
            assert run_config["execution_mode"] == "Parallel"


@pytest.mark.unit
class TestTestSetGeneration:
    """Test test set generation with custom names."""

    def test_bulk_create_test_set_with_custom_name(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test that bulk_create_test_set uses the provided name."""
        custom_name = "My Custom Test Set"
        test_set_data = schemas.TestSetBulkCreate(
            name=custom_name,
            description="A test set with custom name",
            short_description="Custom test set",
            tests=[
                schemas.TestData(
                    messages=[{"role": "user", "content": "Test prompt 1"}],
                    requirement="Security",
                    topic=["Injection", "SQL Injection"],
                )
            ],
        )

        result = test_set_service.bulk_create_test_set(
            db=test_db,
            test_set_data=test_set_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result.name == custom_name
        assert result.description == "A test set with custom name"

    def test_bulk_create_test_set_with_auto_generated_name(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        """Test that bulk_create_test_set auto-generates name when using SDK."""
        # This test simulates the behavior when the SDK generates a test set
        # The SDK will auto-generate a name based on the test set properties
        test_set_data = {
            "name": "Generated Test Set",  # This would come from SDK's set_properties()
            "description": "Auto-generated test set",
            "short_description": "Auto-generated",
            "tests": [
                {
                    "messages": [{"role": "user", "content": "Test prompt 1"}],
                    "requirement": "Security",
                    "topic": "Injection › SQL Injection",
                }
            ],
        }

        result = test_set_service.bulk_create_test_set(
            db=test_db,
            test_set_data=test_set_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert result.name == "Generated Test Set"
        assert len(result.tests) == 1

    def test_a_set_mixes_questions_and_conversations(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        result = test_set_service.bulk_create_test_set(
            db=test_db,
            test_set_data={
                "name": "Mixed",
                "tests": [
                    {
                        "messages": [{"role": "user", "content": "A question"}],
                        "topic": "T",
                        "requirement": "R",
                    },
                    {
                        "simulation": {"goal": "A goal"},
                        "topic": "T",
                        "requirement": "R",
                    },
                ],
            },
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        assert sorted(test.simulate for test in result.tests) == [False, True]

    def test_blank_labels_link_nothing_and_create_no_blank_rows(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        def _blank_rows():
            return sum(
                test_db.query(model).filter(model.name.in_(["", " "])).count()
                for model in (models.Requirement, models.Topic)
            )

        before = _blank_rows()
        result = test_set_service.bulk_create_test_set(
            db=test_db,
            test_set_data={
                "name": "Blank labels",
                "tests": [
                    {
                        "messages": [{"role": "user", "content": "No labels"}],
                        "requirement": "",
                        "topic": " ",
                    }
                ],
            },
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )

        test = result.tests[0]
        assert (test.requirement_id, test.topic_id) == (None, None)
        assert _blank_rows() == before


@pytest.mark.unit
class TestGetTestSetsExcludesExplorer:
    """test_set_crud.get_test_sets must omit explorer sets (general test set list API)."""

    def test_get_test_sets_excludes_explorer_metadata_requirement(
        self, test_db: Session, authenticated_user_id, test_org_id
    ):
        regular = models.TestSet(
            name="Regular set for list filter",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            visibility="organization",
            attributes={"metadata": {"requirements": ["Safety"]}},
        )
        explorer = models.TestSet(
            name="Explorer set for list filter",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            visibility="organization",
            attributes={"metadata": {"requirements": [EXPLORER_REQUIREMENT_NAME]}},
            explorer_row=True,
        )
        test_db.add_all([regular, explorer])
        test_db.commit()

        results = test_set_crud.get_test_sets(
            test_db,
            organization_id=str(test_org_id),
            user_id=str(authenticated_user_id),
            limit=100,
        )
        ids = {ts.id for ts in results}
        assert regular.id in ids
        assert explorer.id not in ids


class TestGetTestSetSoftDeleteContract:
    """services.test_set.get_test_set must raise ItemDeletedException for a
    soft-deleted row, like every other entity's single-item fetch -- not
    silently collapse it into "not found" like get_item does for None."""

    def test_raises_for_deleted_test_set(
        self, test_db: Session, test_org_id, authenticated_user_id
    ):
        from rhesis.backend.app.utils.database_exceptions import ItemDeletedException

        test_set = models.TestSet(
            name="Soft Delete Services Test Set",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test_set)
        test_db.commit()
        test_db.refresh(test_set)

        test_set_crud.delete_test_set(
            test_db, test_set.id, organization_id=test_org_id, user_id=authenticated_user_id
        )

        with pytest.raises(ItemDeletedException):
            test_set_service.get_test_set(test_db, test_set.id, str(test_org_id))

    def test_returns_none_for_nonexistent(self, test_db: Session, test_org_id):
        result = test_set_service.get_test_set(test_db, uuid.uuid4(), str(test_org_id))
        assert result is None


@pytest.mark.unit
class TestHistoryWarning:
    """A run started without preflight still says when written history will fail."""

    def _warning(self, counts, request_mapping):
        test_set = MagicMock(id=uuid.uuid4())
        test_set.name = "Refunds"
        endpoint = MagicMock(request_mapping=request_mapping)
        with patch.object(test_set_crud, "history_counts", return_value=counts):
            return test_set_service.given_turns_warning(MagicMock(), test_set, endpoint)

    def test_history_on_an_endpoint_without_messages_warn(self):
        warning = self._warning({uuid.uuid4(): 2}, {"input": "{{ input }}"})

        assert "2 test(s) with earlier conversation will end in an error" in warning
        assert "{{ messages }}" in warning

    def test_an_endpoint_that_takes_messages_is_not_warned(self):
        assert self._warning({uuid.uuid4(): 2}, {"messages": "{{ messages }}"}) is None

    def test_a_set_without_history_is_not_warned(self):
        assert self._warning({}, {"input": "{{ input }}"}) is None
