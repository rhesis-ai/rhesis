"""
Tests for in-place test execution service.

These tests verify the in-place test execution functionality that runs tests
synchronously without worker infrastructure or database persistence.
"""

from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from faker import Faker
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.services import test_execution
from rhesis.backend.jobs.enums import ResultStatus
from rhesis.backend.jobs.execution.conversation import Conversation
from tests.backend.fixtures.outputs import as_output, conversation, reply
from tests.backend.routes.fixtures.data_factories import (
    RequirementDataFactory,
    TopicDataFactory,
)

# The service resolves models through services/run_models.py, which calls this at its source.
_RESOLVE_MODEL = "rhesis.backend.app.utils.user_model_utils.resolve_model"

fake = Faker()

_TWO_TURNS = conversation([("Hi", "Hello"), ("Bye", "Goodbye")])

# Test shapes for model needs.
ONE_MESSAGE, WRITTEN, SIMULATED = "one_message", "written", "simulated"


@contextmanager
def _ran(output, metrics):
    """The endpoint answers ``output`` and the judge returns ``metrics``."""
    with (
        patch.object(test_execution, "get_endpoint", return_value=MagicMock()),
        patch.object(
            test_execution,
            "_converse",
            AsyncMock(return_value=Conversation(output=as_output(output))),
        ),
        patch.object(test_execution, "_judge", AsyncMock(return_value=metrics or {})),
    ):
        yield


@pytest.fixture(autouse=True)
def mock_dispatch_accrual():
    """Keep accrual off the Celery broker; tests that care assert on the mock."""
    with patch.object(test_execution, "dispatch_accrual") as mock:
        yield mock


# ============================================================================
# Data Factories
# ============================================================================


def create_written_request_data(**overrides):
    """Create written test execution request data."""
    data = {
        "messages": [{"role": "user", "content": fake.paragraph(nb_sentences=3)}],
        "expect": {"replies": [{"response": fake.paragraph(nb_sentences=2)}]},
        "requirement": RequirementDataFactory.minimal_data()["name"],
        "topic": TopicDataFactory.minimal_data()["name"],
    }
    data.update(overrides)
    return data


def create_simulated_request_data(**overrides):
    """Create simulated test execution request data."""
    data = {
        "simulation": {"goal": fake.sentence(nb_words=8), "max_messages": 3},
        "requirement": RequirementDataFactory.minimal_data()["name"],
        "topic": TopicDataFactory.minimal_data()["name"],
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
    async def test_execute_existing_written_test(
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
        """Test execution of an existing written test by test_id."""
        # Create requirement and topic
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

        test = models.Test(
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            messages=[{"role": "user", "content": fake.sentence()}],
            expect_data={"replies": [{"response": fake.sentence()}]},
            requirement_id=requirement.id,
            topic_id=topic.id,
        )
        test_db.add(test)
        test_db.commit()

        request_data = create_test_with_id_request_data(str(test.id))

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran("Test response", {"accuracy": {"score": 0.95, "is_successful": True}}),
        ):
            mock_get_model.return_value = "gpt-4"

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
        assert "prompt_id" not in result
        assert "execution_time" in result
        assert result["execution_time"] >= 0
        assert "test_output" in result
        assert result["test_output"] == reply("Test response").dumped()
        assert "test_metrics" in result
        assert result["test_metrics"]["metrics"]["accuracy"]["is_successful"] is True
        assert "status" in result
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    async def test_execute_inline_written_test(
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
        """Test execution of an inline written test without test_id."""
        # Create requirement for metrics
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_written_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran(
                "Inline test response",
                {"accuracy": {"score": 0.88, "is_successful": True}},
            ),
        ):
            mock_get_model.return_value = "gpt-4"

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
        assert result["execution_time"] >= 0
        assert "test_output" in result
        assert result["test_output"] == reply("Inline test response").dumped()
        assert "test_metrics" in result
        assert result["test_metrics"]["metrics"]["accuracy"]["is_successful"] is True
        assert "status" in result
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    async def test_execute_inline_simulated_test(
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
        """Test execution of an inline simulated test."""
        # Create requirement for metrics
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_simulated_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran(
                _TWO_TURNS,
                {"goal_achievement": {"score": 0.92, "is_successful": True}},
            ),
        ):
            mock_get_model.return_value = "gpt-4"

            # Execute the simulated test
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
        assert result["execution_time"] >= 0
        assert "test_output" in result
        assert result["test_output"] == _TWO_TURNS.dumped()
        assert "test_metrics" in result
        assert result["test_metrics"]["metrics"]["goal_achievement"]["is_successful"] is True
        assert "status" in result
        assert result["status"] == ResultStatus.PASS.value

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

        request_data = create_written_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran("Test response", None),
        ):
            mock_get_model.return_value = "gpt-4"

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
        assert result["execution_time"] >= 0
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
        request_data = create_written_request_data(requirement="NonExistentRequirement")

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran("Test response", {}),
        ):
            mock_get_model.return_value = "gpt-4"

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

        request_data = create_written_request_data(requirement=requirement.name)

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran("Test response", {"accuracy": {"score": 0.3, "is_successful": False}}),
        ):
            mock_get_model.return_value = "gpt-4"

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

        request_data = create_written_request_data(requirement=requirement.name)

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
        assert inline_test.messages[0]["content"] == request_data["messages"][0]["content"]

    def test_create_inline_test_without_requirement(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization
    ):
        """Test creating an inline test without requirement."""
        request_data = create_written_request_data()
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

    def test_an_inline_topic_is_given_as_levels(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization
    ):
        request_data = create_written_request_data(topic=["Harmful", "Jailbreak/DAN"])

        inline_test = test_execution._create_inplace_test(
            request_data=request_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )

        assert inline_test.topic == "Harmful › Jailbreak/DAN"

    def test_create_inline_simulated_test(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization, db_status
    ):
        """Test creating an inline simulated test."""
        # Create requirement
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_simulated_request_data(requirement=requirement.name)

        # Create inline test
        inline_test = test_execution._create_inplace_test(
            request_data=request_data,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )

        # Verify inline test object
        assert inline_test is not None
        assert inline_test.simulate is True
        assert inline_test.goal == request_data["simulation"]["goal"]
        assert inline_test.requirement is not None

    def test_create_inline_test_simulates_or_sends_its_message(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization, db_status
    ):
        """A simulation simulates; one written message is sent."""
        simulated = test_execution._create_inplace_test(
            request_data={"simulation": {"goal": "Test goal"}},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )
        assert simulated.simulate is True
        assert simulated.goal == "Test goal"

        single = test_execution._create_inplace_test(
            request_data={"messages": [{"role": "user", "content": "Test prompt"}]},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )
        assert single.simulate is False
        assert [message["content"] for message in single.messages] == ["Test prompt"]

    def test_create_inline_test_from_a_dumped_request(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization
    ):
        """The route dumps every field, so the ones left out arrive as None."""
        from rhesis.backend.app.schemas.test import TestExecuteRequest

        request = TestExecuteRequest(
            endpoint_id="11111111-1111-4111-8111-111111111111",
            simulation={"goal": "Book a table"},
        )
        simulated = test_execution._create_inplace_test(
            request_data=request.model_dump(mode="json"),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )
        assert simulated.simulate is True
        assert simulated.goal == "Book a table"

        request = TestExecuteRequest(
            endpoint_id="11111111-1111-4111-8111-111111111111",
            messages=[{"role": "user", "content": "Hi"}],
        )
        single = test_execution._create_inplace_test(
            request_data=request.model_dump(mode="json"),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )
        assert [message["content"] for message in single.messages] == ["Hi"]

    def test_create_inline_test_from_messages(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization
    ):
        """Written messages, history among them, and no simulation."""
        inline_test = test_execution._create_inplace_test(
            request_data={
                "messages": [
                    {"role": "user", "content": "Hi"},
                    {"role": "assistant", "content": "Hello"},
                    {"role": "user", "content": "What now?"},
                ],
            },
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            db=test_db,
        )

        assert inline_test.simulate is False
        assert [(message["role"], message["content"]) for message in inline_test.messages] == [
            ("user", "Hi"),
            ("assistant", "Hello"),
            ("user", "What now?"),
        ]

    def test_judging_an_inline_test_keeps_the_callers_project(
        self, test_db: Session, authenticated_user_id, test_org_id, test_organization
    ):
        """Resolving its metrics must not drop the project the endpoint is looked up in."""
        from rhesis.backend.app.database import _SCOPE_KEY, bind_scope_to_session, scope_project_id

        project_id = str(uuid4())
        previous = test_db.info.get(_SCOPE_KEY)
        bind_scope_to_session(test_db, test_org_id, authenticated_user_id, project_id)
        try:
            inline_test = test_execution._create_inplace_test(
                request_data={"messages": [{"role": "user", "content": "Hi"}]},
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                db=test_db,
            )
            test_execution._model_needs(
                test_db, inline_test, test_org_id, authenticated_user_id, True
            )

            assert inline_test.project_id == project_id
            assert scope_project_id(test_db) == project_id
        finally:
            if previous is not None:
                bind_scope_to_session(
                    test_db,
                    previous.organization_id or "",
                    previous.user_id or "",
                    previous.project_id or "",
                )


@pytest.mark.unit
class TestEdgeCases:
    """Test edge cases and error handling."""

    @pytest.mark.asyncio
    async def test_execute_with_special_characters_in_the_input(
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
        """Test execution with special characters in the input."""
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_written_request_data(
            requirement=requirement.name,
            messages=[
                {"role": "user", "content": "Test with émoji 🧪 and spëcial chars! @#$%^&*()"}
            ],
            expect_data={"replies": [{"response": "Response with 测试 тест テスト"}]},
        )

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran(
                "Special char response",
                {"accuracy": {"score": 0.85, "is_successful": True}},
            ),
        ):
            mock_get_model.return_value = "gpt-4"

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
    async def test_execute_with_an_empty_input(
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
        """Test execution with an empty input."""
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_written_request_data(
            requirement=requirement.name, messages=[{"role": "user", "content": ""}]
        )

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran("Empty input response", {}),
        ):
            mock_get_model.return_value = "gpt-4"

            result = await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                evaluate_metrics=False,
            )

        # Should handle an empty input
        assert result is not None
        assert "test_id" in result

    @pytest.mark.asyncio
    async def test_execute_with_a_full_simulation(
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
        """Test execution with complex simulated configuration."""
        requirement = models.Requirement(
            name=RequirementDataFactory.minimal_data()["name"],
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            status_id=db_status.id,
        )
        test_db.add(requirement)
        test_db.commit()

        request_data = create_simulated_request_data(
            requirement=requirement.name,
            simulation={
                "max_turns": 5,
                "scenario": "Complex scenario",
                "instructions": "Constraint 1. Constraint 2.",
            },
            expect={
                "goal": "Complex simulated goal with nested data",
                "restrictions": "Multiple criteria to meet",
            },
        )

        # Mock the evaluation model and runner
        with (
            patch("rhesis.backend.app.utils.user_model_utils.resolve_model") as mock_get_model,
            _ran(
                _TWO_TURNS,
                {"goal_achievement": {"score": 0.88, "passed": True}},
            ),
        ):
            mock_get_model.return_value = "gpt-4"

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
        assert result["test_id"]


@pytest.mark.unit
class TestInPlaceExecutionPrefetchRunsOffTheLoop:
    """Model resolution and the test lookup happen before the first await.

    They are psycopg calls reached from an ``async def`` handler, so they must
    run in a worker thread. The steps this service runs afterwards still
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
        # Simulates, so both models are needed and resolved.
        inline_test.simulate = True
        inline_test.messages = []

        def _load(*_args, **_kwargs):
            threads.append(threading.get_ident())
            return inline_test

        with (
            patch(_RESOLVE_MODEL, _resolve),
            patch.object(test_execution, "_load_test_for_execution", _load),
            _ran("1", {}),
        ):
            result = await test_execution.execute_test_in_place(
                db=MagicMock(),
                request_data={"messages": [{"role": "user", "content": "hi"}]},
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

    def _prepare(self, shape, backends, evaluate_metrics=True, resolve=None):
        inline_test = MagicMock()
        inline_test.id = uuid4()
        inline_test.simulate = shape == SIMULATED
        inline_test.messages = {
            ONE_MESSAGE: [{"role": "user", "content": "hi"}],
            WRITTEN: [{"role": "user", "content": "hi"}, {"role": "user", "content": "and then?"}],
            SIMULATED: [],
        }[shape]

        with (
            patch(_RESOLVE_MODEL, resolve or (lambda _db, _who, purpose, override=None: purpose)),
            patch.object(test_execution, "_load_test_for_execution", return_value=inline_test),
            patch.object(test_execution, "MetricScopes"),
            patch.object(test_execution, "metric_backends", return_value=backends),
        ):
            evaluation, execution, *_ = test_execution._prepare_execution(
                MagicMock(), {}, str(uuid4()), str(uuid4()), evaluate_metrics, MagicMock()
            )
        return evaluation, execution

    def test_sdk_only_single_turn_builds_no_model(self):
        assert self._prepare(ONE_MESSAGE, ["sdk"]) == (None, None)

    def test_llm_metric_builds_only_the_evaluation_model(self):
        assert self._prepare(ONE_MESSAGE, ["rhesis", "sdk"]) == ("evaluation", None)

    def test_single_turn_without_metric_evaluation_builds_no_model(self):
        assert self._prepare(ONE_MESSAGE, ["rhesis"], evaluate_metrics=False) == (None, None)

    def test_simulated_test_builds_both(self):
        assert self._prepare(SIMULATED, ["sdk"]) == ("evaluation", "execution")

    def test_scripted_conversation_without_llm_metrics_builds_no_model(self):
        """Nothing drives a scripted conversation, and its metrics decide the judge."""
        assert self._prepare(WRITTEN, ["sdk"]) == (None, None)

    def test_an_unbuildable_needed_model_is_reported_as_not_configured(self):
        from rhesis.backend.app.utils.model_errors import (
            ModelConfigurationError,
            ModelNotConfiguredError,
        )

        def _broken(*_args, **_kwargs):
            raise ModelConfigurationError("API key not found for provider 'openai'")

        with pytest.raises(ModelNotConfiguredError) as exc_info:
            self._prepare(ONE_MESSAGE, ["rhesis"], resolve=_broken)

        assert exc_info.value.purpose == "evaluation"
        # The same broken model does not stop a test that never uses it.
        assert self._prepare(ONE_MESSAGE, ["sdk"], resolve=_broken) == (None, None)


@pytest.mark.unit
class TestInPlaceExecutionAccruesUsage:
    """`POST /tests/execute` checks the TEST_EXECUTIONS quota, so it must also count toward it."""

    def _inline_test(self):
        inline_test = MagicMock()
        inline_test.id = uuid4()
        inline_test.simulate = False
        inline_test.messages = [{"role": "user", "content": "hi"}]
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
                return_value=inline_test,
            ),
            _ran("1", {}),
        ):
            await test_execution.execute_test_in_place(
                db=MagicMock(),
                request_data={"messages": [{"role": "user", "content": "hi"}]},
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
                return_value=inline_test,
            ),
            patch.object(test_execution, "get_endpoint", return_value=MagicMock()),
            patch.object(test_execution, "_converse", side_effect=RuntimeError("endpoint down")),
        ):
            with pytest.raises(RuntimeError):
                await test_execution.execute_test_in_place(
                    db=MagicMock(),
                    request_data={"messages": [{"role": "user", "content": "hi"}]},
                    endpoint_id=str(uuid4()),
                    organization_id=str(uuid4()),
                    user_id=str(uuid4()),
                    evaluate_metrics=False,
                )

        mock_dispatch_accrual.assert_not_called()


@pytest.mark.unit
class TestInlineTestLabels:
    """An inline test runs without labels; the requirement only picks its metrics."""

    def test_a_message_alone_is_enough(self):
        from rhesis.backend.app.schemas.test import TestExecuteRequest

        request = TestExecuteRequest(
            endpoint_id=uuid4(), messages=[{"role": "user", "content": "Hi"}]
        )

        assert (request.requirement, request.topic) == (None, None)

    def test_the_topic_is_a_list_or_a_typed_path(self):
        from rhesis.backend.app.schemas.test import TestExecuteRequest

        messages = [{"role": "user", "content": "Hi"}]
        as_list = TestExecuteRequest(endpoint_id=uuid4(), messages=messages, topic=["A", "B"])
        typed = TestExecuteRequest(endpoint_id=uuid4(), messages=messages, topic="A > B")

        assert (as_list.topic, typed.topic) == (["A", "B"], "A > B")

    def test_without_messages_or_a_simulation_it_is_refused(self):
        from pydantic import ValidationError

        from rhesis.backend.app.schemas.test import TestExecuteRequest

        with pytest.raises(ValidationError):
            TestExecuteRequest(endpoint_id=uuid4(), requirement="R")
