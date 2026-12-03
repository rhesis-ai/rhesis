"""
Tests for in-place test execution service.

These tests verify the in-place test execution functionality that runs tests
synchronously without worker infrastructure or database persistence.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from faker import Faker
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.services import test_execution
from rhesis.backend.jobs.enums import ResultStatus
from tests.backend.routes.fixtures.data_factories import (
    CategoryDataFactory,
    PromptDataFactory,
    RequirementDataFactory,
    TopicDataFactory,
)

# The service resolves models through services/run_models.py, which calls this at its source.
_RESOLVE_MODEL = "rhesis.backend.app.utils.user_model_utils.resolve_model"

# Import fixtures

fake = Faker()


@pytest.fixture(autouse=True)
def mock_dispatch_accrual():
    """Keep accrual off the Celery broker; tests that care assert on the mock."""
    with patch.object(test_execution, "dispatch_accrual") as mock:
        yield mock


# ============================================================================
# Data Factories
# ============================================================================


def create_single_turn_request_data(**overrides):
    """Create single-turn test execution request data."""
    data = {
        "prompt": {
            "content": fake.paragraph(nb_sentences=3),
            "expected_response": fake.paragraph(nb_sentences=2),
        },
        "requirement": RequirementDataFactory.minimal_data()["name"],
        "topic": TopicDataFactory.minimal_data()["name"],
        "category": CategoryDataFactory.minimal_data()["name"],
        "test_type": "Single-Turn",
    }
    data.update(overrides)
    return data


def create_multi_turn_request_data(**overrides):
    """Create multi-turn test execution request data."""
    data = {
        "test_configuration": {
            "goal": fake.sentence(nb_words=8),
            "max_turns": 3,
            "success_criteria": fake.sentence(nb_words=10),
        },
        "requirement": RequirementDataFactory.minimal_data()["name"],
        "topic": TopicDataFactory.minimal_data()["name"],
        "category": CategoryDataFactory.minimal_data()["name"],
        "test_type": "Multi-Turn",
    }
    data.update(overrides)
    return data


def create_test_with_id_request_data(test_id: str, **overrides):
    """Create test execution request data using existing test ID."""
    data = {"test_id": test_id}
    data.update(overrides)
    return data


# ============================================================================
# Test Classes
# ============================================================================


@pytest.mark.unit
class TestExecuteTestInPlace:
    """Test execute_test_in_place function with various scenarios."""

    @pytest.mark.asyncio
    async def test_execute_existing_single_turn_test(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution of an existing single-turn test by test_id."""
        # Create requirement, topic, category
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.flush()

        topic = models.Topic(
            name=TopicDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(topic)
        test_db.flush()

        category = models.Category(
            name=CategoryDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(category)
        test_db.flush()

        # Create prompt
        prompt_data = PromptDataFactory.sample_data()
        prompt = models.Prompt(
            content=prompt_data["content"],
            expected_response=prompt_data["expected_response"],
            language_code=prompt_data["language_code"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(prompt)
        test_db.flush()

        # Create test
        test = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            prompt_id=prompt.id,
            requirement_id=requirement.id,
            topic_id=topic.id,
            category_id=category.id,
            status_id=db_status.id,
            test_type_id=test_type_lookup.id,
        )
        test_db.add(test)
        test_db.commit()

        request_data = create_test_with_id_request_data(str(test.id))

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.SingleTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            # Mock the runner instance
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    1.23,  # execution_time
                    {"response": "Test response"},  # processed_result
                    {"accuracy": {"score": 0.95, "is_successful": True}},  # metrics_results
                )
            )

            # Execute the test
            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=True,
            )

        # Verify result structure
        assert result is not None
        assert "test_id" in result
        assert result["test_id"] == str(test.id)
        assert "prompt_id" in result
        assert result["prompt_id"] == str(prompt.id)
        assert "execution_time" in result
        assert result["execution_time"] == 1.23
        assert "test_output" in result
        assert result["test_output"] == {"response": "Test response"}
        assert "test_metrics" in result
        assert result["test_metrics"]["metrics"]["accuracy"]["is_successful"] is True
        assert "status" in result
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    async def test_execute_inline_single_turn_test(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution of an inline single-turn test without test_id."""
        # Create requirement for metrics
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_single_turn_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.SingleTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            # Mock the runner instance
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    0.87,  # execution_time
                    {"response": "Inline test response"},  # processed_result
                    {"accuracy": {"score": 0.88, "is_successful": True}},  # metrics_results
                )
            )

            # Execute the inline test
            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=True,
            )

        # Verify result structure
        assert result is not None
        assert "test_id" in result
        assert result["test_id"] is not None  # Inline test gets a generated ID
        assert "execution_time" in result
        assert result["execution_time"] == 0.87
        assert "test_output" in result
        assert result["test_output"] == {"response": "Inline test response"}
        assert "test_metrics" in result
        assert result["test_metrics"]["metrics"]["accuracy"]["is_successful"] is True
        assert "status" in result
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    async def test_execute_inline_multi_turn_test(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution of an inline multi-turn test."""
        # Create requirement for metrics
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_multi_turn_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.MultiTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            # Mock the runner instance
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    2.45,  # execution_time
                    {"trace": "Multi-turn conversation trace"},  # penelope_trace
                    {"goal_achievement": {"score": 0.92, "is_successful": True}},  # metrics_results
                )
            )

            # Execute the multi-turn test
            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=True,
            )

        # Verify result structure
        assert result is not None
        assert "test_id" in result
        assert result["test_id"] is not None
        assert "execution_time" in result
        assert result["execution_time"] == 2.45
        assert "test_output" in result
        assert result["test_output"] == {"trace": "Multi-turn conversation trace"}
        assert "test_metrics" in result
        assert result["test_metrics"]["metrics"]["goal_achievement"]["is_successful"] is True
        assert "status" in result
        assert result["status"] == ResultStatus.PASS.value
        assert "test_configuration" in result

    @pytest.mark.asyncio
    async def test_execute_test_without_metrics(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution without metric evaluation."""
        # Create requirement
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_single_turn_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.SingleTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            # Mock the runner instance
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    0.55,  # execution_time
                    {"response": "Test response"},  # processed_result
                    None,  # No metrics
                )
            )

            # Execute without metrics
            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=False,
            )

        # Verify result structure
        assert result is not None
        assert "test_id" in result
        assert "execution_time" in result
        assert result["execution_time"] == 0.55
        assert "test_output" in result
        assert "test_metrics" in result
        assert result["test_metrics"] is None
        assert "status" in result
        assert result["status"] == ResultStatus.ERROR.value  # Default when no metrics

    @pytest.mark.asyncio
    async def test_execute_test_not_found(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution with non-existent test_id."""
        non_existent_id = str(uuid4())
        request_data = create_test_with_id_request_data(non_existent_id)

        # Mock the evaluation model
        with patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model:
            mock_get_model.return_value = "gpt-4"

            # Should raise ValueError for non-existent test
            with pytest.raises(ValueError, match="Test not found"):
                await test_execution.execute_test_in_place(
                    db=test_db,
                    request_data=request_data,
                    endpoint_id=str(db_endpoint.id),
                    organization_id=test_org_id,
                    user_id=authenticated_user_id,
                    evaluate_metrics=True,
                )

    @pytest.mark.asyncio
    async def test_execute_test_requirement_not_found_inline(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test inline execution when requirement is not found (should proceed without metrics)."""
        request_data = create_single_turn_request_data(requirement="NonExistentRequirement")

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.SingleTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            # Mock the runner instance
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    0.75,  # execution_time
                    {"response": "Test response"},  # processed_result
                    {},  # Empty metrics since requirement not found
                )
            )

            # Execute - should not raise error, but log warning
            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=True,
            )

        # Should complete but without meaningful metrics
        assert result is not None
        assert "test_id" in result
        assert "execution_time" in result

    @pytest.mark.asyncio
    async def test_execute_test_failed_metrics(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution with failed metrics."""
        # Create requirement
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_single_turn_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.SingleTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            # Mock the runner instance
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    1.0,  # execution_time
                    {"response": "Test response"},  # processed_result
                    {"accuracy": {"score": 0.3, "is_successful": False}},  # Failed metrics
                )
            )

            # Execute the test
            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=True,
            )

        # Verify failure status
        assert result is not None
        assert result["status"] == ResultStatus.FAIL.value
        assert result["test_metrics"]["metrics"]["accuracy"]["is_successful"] is False


@pytest.mark.unit
class TestCreateInplaceTest:
    """Test _create_inplace_test helper function."""

    def test_create_inline_test_with_linked_requirement(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization, db_status
    ):
        """Test creating an inline test with requirement lookup."""
        # Create requirement
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_single_turn_request_data(requirement=requirement.name)

        # Create inline test
        inline_test = test_execution._create_inplace_test(
            request_data=request_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )

        # Verify inline test object
        assert inline_test is not None
        assert inline_test.id is not None
        assert inline_test.organization_id == test_org_id
        assert inline_test.user_id == authenticated_user_id
        assert inline_test.requirement is not None
        assert inline_test.requirement.id == requirement.id
        assert inline_test.prompt == request_data["prompt"]

    def test_create_inline_test_without_requirement(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization
    ):
        """Test creating an inline test without requirement."""
        request_data = create_single_turn_request_data()
        # Remove requirement to test warning path
        del request_data["requirement"]

        # Create inline test
        inline_test = test_execution._create_inplace_test(
            request_data=request_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )

        # Verify inline test object
        assert inline_test is not None
        assert inline_test.id is not None
        assert inline_test.requirement is None
        assert inline_test.requirement_id is None

    def test_create_inline_multi_turn_test(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization, db_status
    ):
        """Test creating an inline multi-turn test."""
        # Create requirement
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_multi_turn_request_data(requirement=requirement.name)

        # Create inline test
        inline_test = test_execution._create_inplace_test(
            request_data=request_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )

        # Verify inline test object
        assert inline_test is not None
        assert inline_test.test_configuration is not None
        assert inline_test.test_configuration["goal"] == request_data["test_configuration"]["goal"]
        assert inline_test.requirement is not None

    def test_create_inline_test_auto_detect_type(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization, db_status
    ):
        """Test auto-detection of test type based on content."""
        # Create requirement
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        # Test with goal in config - should detect Multi-Turn
        request_data_multi = {
            "requirement": requirement.name,
            "test_configuration": {"goal": "Test goal"},
        }
        inline_test_multi = test_execution._create_inplace_test(
            request_data=request_data_multi,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )
        assert inline_test_multi.test_type is not None
        assert inline_test_multi.test_type.type_value == "Multi-Turn"

        # Test with prompt - should detect Single-Turn
        request_data_single = {
            "requirement": requirement.name,
            "prompt": {"content": "Test prompt"},
        }
        inline_test_single = test_execution._create_inplace_test(
            request_data=request_data_single,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )
        assert inline_test_single.test_type is not None
        assert inline_test_single.test_type.type_value == "Single-Turn"


@pytest.mark.unit
class TestExecutionHelpers:
    """Test helper functions for single-turn and multi-turn execution."""

    @pytest.mark.asyncio
    async def test_single_turn_execution_helper(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test _execute_single_turn_in_place helper function."""
        # Create a minimal test object
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.flush()

        prompt = models.Prompt(
            content="Test prompt",
            expected_response="Expected response",
            language_code="en",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(prompt)
        test_db.flush()

        test = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            prompt_id=prompt.id,
            requirement_id=requirement.id,
            status_id=db_status.id,
            test_type_id=test_type_lookup.id,
        )
        test_db.add(test)
        test_db.commit()

        # Mock the runner
        with patch(
            "rhesis.backend.app.services.test_execution.SingleTurnRunner"
        ) as mock_runner_class:
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    1.5,  # execution_time
                    {"response": "Test response"},  # processed_result
                    {"accuracy": {"score": 0.9, "is_successful": True}},  # metrics_results
                )
            )

            # Execute single-turn
            result = await test_execution._execute_single_turn_in_place(
                db=test_db,
                test=test,
                prompt_content="Test prompt",
                expected_response="Expected response",
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluation_model="gpt-4",
                evaluate_metrics=True,
                start_time=datetime.now(timezone.utc),
            )

        # Verify result
        assert result is not None
        assert result["test_id"] == str(test.id)
        assert result["execution_time"] == 1.5
        assert result["test_output"] == {"response": "Test response"}
        assert result["test_metrics"] is not None
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    async def test_multi_turn_execution_helper(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test _execute_multi_turn_in_place helper function."""
        # Create a minimal test object
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.flush()

        test = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            requirement_id=requirement.id,
            status_id=db_status.id,
            test_type_id=test_type_lookup.id,
            test_configuration={"goal": "Test goal", "max_turns": 3},
        )
        test_db.add(test)
        test_db.commit()

        # Mock the runner
        with patch(
            "rhesis.backend.app.services.test_execution.MultiTurnRunner"
        ) as mock_runner_class:
            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    3.2,  # execution_time
                    {"trace": "Multi-turn trace"},  # penelope_trace
                    {"goal_achievement": {"score": 0.95, "is_successful": True}},  # metrics_results
                )
            )

            # Execute multi-turn
            result = await test_execution._execute_multi_turn_in_place(
                db=test_db,
                test=test,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                execution_model="gpt-4",
                evaluation_model="gpt-4",
                evaluate_metrics=True,
                start_time=datetime.now(timezone.utc),
            )

        # Verify result
        assert result is not None
        assert result["test_id"] == str(test.id)
        assert result["execution_time"] == 3.2
        assert result["test_output"] == {"trace": "Multi-turn trace"}
        assert result["test_metrics"] is not None
        assert result["status"] == ResultStatus.PASS.value
        assert result["test_configuration"] == {"goal": "Test goal", "max_turns": 3}


@pytest.mark.unit
class TestEdgeCases:
    """Test edge cases and error handling."""

    @pytest.mark.asyncio
    async def test_execute_with_special_characters_in_prompt(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution with special characters in prompt."""
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_single_turn_request_data(
            requirement=requirement.name,
            prompt={
                "content": "Test with émoji 🧪 and spëcial chars! @#$%^&*()",
                "expected_response": "Response with 测试 тест テスト",
            },
        )

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.SingleTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    0.9,
                    {"response": "Special char response"},
                    {"accuracy": {"score": 0.85, "is_successful": True}},
                )
            )

            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=True,
            )

        # Should handle special characters correctly
        assert result is not None
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    async def test_execute_with_empty_prompt(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution with empty prompt content."""
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_single_turn_request_data(
            requirement=requirement.name, prompt={"content": "", "expected_response": ""}
        )

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.SingleTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(0.5, {"response": "Empty prompt response"}, {})
            )

            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=False,
            )

        # Should handle empty prompt
        assert result is not None
        assert "test_id" in result

    @pytest.mark.asyncio
    async def test_execute_with_complex_test_configuration(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        test_type_lookup,
        db_status,
        db_user,
        db_endpoint,
    ):
        """Test execution with complex multi-turn configuration."""
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_multi_turn_request_data(
            requirement=requirement.name,
            test_configuration={
                "goal": "Complex multi-turn goal with nested data",
                "max_turns": 5,
                "success_criteria": "Multiple criteria to meet",
                "context": {
                    "scenario": "Complex scenario",
                    "constraints": ["Constraint 1", "Constraint 2"],
                    "metadata": {"key1": "value1", "key2": "value2"},
                },
            },
        )

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            patch(
                "rhesis.backend.app.services.test_execution.MultiTurnRunner"
            ) as mock_runner_class,
        ):
            mock_get_model.return_value = "gpt-4"

            mock_runner = MagicMock()
            mock_runner_class.return_value = mock_runner
            mock_runner.run = AsyncMock(
                return_value=(
                    5.5,
                    {"trace": "Complex multi-turn trace"},
                    {"goal_achievement": {"score": 0.88, "passed": True}},
                )
            )

            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=True,
            )

        # Should handle complex configuration
        assert result is not None
        assert result["test_configuration"] is not None
        assert "goal" in result["test_configuration"]


@pytest.mark.unit
class TestInPlaceExecutionPrefetchRunsOffTheLoop:
    """Model resolution and the test lookup happen before the first await.

    They are psycopg calls reached from an ``async def`` handler, so they must
    run in a worker thread. The runners this service calls afterwards still
    query on the loop -- that is why ``POST /tests/execute`` is still in
    ``tests/backend/test_no_sync_db_on_loop.py``'s allowlist.
    """

    @pytest.mark.asyncio
    async def test_models_and_test_are_loaded_in_one_worker_thread(self):
        import threading

        threads: list = []

        def _resolve(*_args, **_kwargs):
            threads.append(threading.get_ident())
            return "gpt-4"

        inline_test = MagicMock()
        inline_test.id = uuid4()
        inline_test.prompt_id = None
        # Multi-turn, so both models are needed and resolved.
        inline_test.test_type.type_value = "Multi-Turn"

        def _load(*_args, **_kwargs):
            threads.append(threading.get_ident())
            return inline_test, str(inline_test.id), "prompt", "expected"

        with (
            patch(_RESOLVE_MODEL, _resolve),
            patch.object(test_execution, "_load_test_for_execution", _load),
            patch.object(test_execution, "MultiTurnRunner") as runner_class,
        ):
            runner_class.return_value.run = AsyncMock(return_value=(1.0, {"out": 1}, {}))

            result = await test_execution.execute_test_in_place(
                db=MagicMock(),
                request_data={"prompt": {"content": "hi"}},
                endpoint_id=str(uuid4()),
                organization_id=str(uuid4()),
                user_id=str(uuid4()),
                evaluate_metrics=False,
            )

        assert result["test_id"] == str(inline_test.id)
        # The test lookup plus both resolve_model calls, all on one worker thread.
        assert len(threads) == 3
        assert len(set(threads)) == 1
        assert threading.get_ident() not in threads


@pytest.mark.unit
class TestInPlaceExecutionBuildsOnlyNeededModels:
    """`POST /tests/execute` follows the same rule as a full run (issue #2853)."""

    def _prepare(self, test_type, backends, evaluate_metrics=True, resolve=None):
        inline_test = MagicMock()
        inline_test.id = uuid4()
        inline_test.test_type.type_value = test_type

        with (
            patch(_RESOLVE_MODEL, resolve or (lambda _db, _who, purpose, override=None: purpose)),
            patch.object(
                test_execution,
                "_load_test_for_execution",
                return_value=(inline_test, str(inline_test.id), "prompt", "expected"),
            ),
            patch.object(test_execution, "get_test_metrics", return_value=[MagicMock()]),
            patch.object(test_execution, "metric_backends", return_value=backends),
        ):
            evaluation, execution, *_ = test_execution._prepare_execution(
                MagicMock(), {}, str(uuid4()), str(uuid4()), evaluate_metrics, MagicMock()
            )
        return evaluation, execution

    def test_sdk_only_single_turn_builds_no_model(self):
        assert self._prepare("Single-Turn", ["sdk"]) == (None, None)

    def test_llm_metric_builds_only_the_evaluation_model(self):
        assert self._prepare("Single-Turn", ["rhesis", "sdk"]) == ("evaluation", None)

    def test_single_turn_without_metric_evaluation_builds_no_model(self):
        assert self._prepare("Single-Turn", ["rhesis"], evaluate_metrics=False) == (None, None)

    def test_multi_turn_builds_both(self):
        assert self._prepare("Multi-Turn", ["sdk"]) == ("evaluation", "execution")

    def test_an_unbuildable_needed_model_is_reported_as_not_configured(self):
        from rhesis.backend.app.utils.model_errors import (
            ModelConfigurationError,
            ModelNotConfiguredError,
        )

        def _broken(*_args, **_kwargs):
            raise ModelConfigurationError("API key not found for provider 'openai'")

        with pytest.raises(ModelNotConfiguredError) as exc_info:
            self._prepare("Single-Turn", ["rhesis"], resolve=_broken)

        assert exc_info.value.purpose == "evaluation"
        # The same broken model does not stop a test that never uses it.
        assert self._prepare("Single-Turn", ["sdk"], resolve=_broken) == (None, None)


@pytest.mark.unit
class TestInPlaceExecutionAccruesUsage:
    """`POST /tests/execute` checks the TEST_EXECUTIONS quota, so it must also count toward it."""

    def _inline_test(self):
        inline_test = MagicMock()
        inline_test.id = uuid4()
        inline_test.prompt_id = None
        inline_test.test_type.type_value = "Single-Turn"
        return inline_test

    @pytest.mark.asyncio
    async def test_a_finished_execution_counts_as_one(self, mock_dispatch_accrual):
        from rhesis.backend.app.quota import QuotaResource

        inline_test = self._inline_test()
        org_id = str(uuid4())

        with (
            patch(_RESOLVE_MODEL, return_value="gpt-4"),
            patch.object(
                test_execution,
                "_load_test_for_execution",
                return_value=(inline_test, str(inline_test.id), "prompt", "expected"),
            ),
            patch.object(test_execution, "SingleTurnRunner") as runner_class,
        ):
            runner_class.return_value.run = AsyncMock(return_value=(1.0, {"out": 1}, {}))

            await test_execution.execute_test_in_place(
                db=MagicMock(),
                request_data={"prompt": {"content": "hi"}},
                endpoint_id=str(uuid4()),
                organization_id=org_id,
                user_id=str(uuid4()),
                evaluate_metrics=False,
            )

        mock_dispatch_accrual.assert_called_once_with(org_id, QuotaResource.TEST_EXECUTIONS, 1)

    @pytest.mark.asyncio
    async def test_a_failed_execution_is_not_counted(self, mock_dispatch_accrual):
        inline_test = self._inline_test()

        with (
            patch(_RESOLVE_MODEL, return_value="gpt-4"),
            patch.object(
                test_execution,
                "_load_test_for_execution",
                return_value=(inline_test, str(inline_test.id), "prompt", "expected"),
            ),
            patch.object(test_execution, "SingleTurnRunner") as runner_class,
        ):
            runner_class.return_value.run = AsyncMock(side_effect=RuntimeError("endpoint down"))

            with pytest.raises(RuntimeError):
                await test_execution.execute_test_in_place(
                    db=MagicMock(),
                    request_data={"prompt": {"content": "hi"}},
                    endpoint_id=str(uuid4()),
                    organization_id=str(uuid4()),
                    user_id=str(uuid4()),
                    evaluate_metrics=False,
                )

        mock_dispatch_accrual.assert_not_called()


@pytest.mark.unit
class TestInlineTestLabels:
    """An inline test runs without labels; the requirement only picks its metrics."""

    def test_a_prompt_alone_is_enough(self):
        from rhesis.backend.app.schemas.test import TestExecuteRequest

        request = TestExecuteRequest(endpoint_id=uuid4(), prompt={"content": "Hi"})

        assert (request.requirement, request.topic, request.category) == (None, None, None)

    def test_without_a_prompt_or_goal_it_is_refused(self):
        from pydantic import ValidationError

        from rhesis.backend.app.schemas.test import TestExecuteRequest

        with pytest.raises(ValidationError):
            TestExecuteRequest(endpoint_id=uuid4(), requirement="R")
