"""``POST /tests/execute``'s service: one test, run while the client waits, saving no result.

The endpoint call, the judges and Penelope are faked; the rest is the real flow.
"""

import threading
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from faker import Faker
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestType
from rhesis.backend.app.database import bind_scope_to_session
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.services import test_execution
from rhesis.backend.app.services.test_interpretation import ContractResolution
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup
from rhesis.backend.app.utils.model_errors import (
    ModelConfigurationError,
    ModelNotConfiguredError,
)
from rhesis.backend.jobs.enums import ResultStatus
from rhesis.backend.jobs.execution.batch.invocation import TestOutput
from tests.backend.routes.fixtures.data_factories import (
    CategoryDataFactory,
    RequirementDataFactory,
    TopicDataFactory,
)

# The service resolves models through services/run_models.py, which calls this at its source.
_RESOLVE_MODEL = "rhesis.backend.app.utils.user_model_utils.resolve_model"
_INVOKE = "rhesis.backend.app.services.endpoint.EndpointService.invoke_endpoint"
_RESOLVE_CONTRACT = "rhesis.backend.app.services.test_interpretation.resolve_multi_turn_contract"

fake = Faker()


@pytest.fixture(autouse=True)
def mock_dispatch_accrual():
    """Keep accrual off the Celery broker; tests that care assert on the mock."""
    with patch.object(test_execution, "dispatch_accrual") as mock:
        yield mock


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


@pytest.fixture
def requirement(test_db, test_org_id, authenticated_user_id, db_status, db_endpoint):
    row = models.Requirement(
        name=RequirementDataFactory.minimal_data()["name"],
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        status_id=db_status.id,
    )
    test_db.add(row)
    test_db.commit()
    return row


@pytest.fixture
def run(test_db, test_org_id, authenticated_user_id, db_endpoint):
    """Runs a request in the endpoint's project. ``run.invoke``, ``run.score`` and
    ``run.penelope`` are the fakes it ran with."""
    bind_scope_to_session(test_db, test_org_id, authenticated_user_id, str(db_endpoint.project_id))
    conversation = {
        "goal_achieved": True,
        "conversation_summary": [{"penelope_message": "hi", "target_response": "hello"}],
        "metrics": {"Goal Achievement": {"score": 0.9, "is_successful": True}},
    }

    async def execute(request_data, metrics=None, **kwargs):
        # Given metrics stand in for the judges; without them the real scoring runs.
        scoring = {"return_value": metrics} if metrics else {"wraps": test_execution.score}
        with (
            patch(_RESOLVE_MODEL, return_value="gpt-4"),
            patch(_INVOKE, execute.invoke),
            patch(_RESOLVE_CONTRACT, return_value=ContractResolution({"c": 1}, True)),
            patch.object(
                test_execution, "build_penelope", AsyncMock(return_value=execute.penelope)
            ),
            patch.object(test_execution, "score", AsyncMock(**scoring)) as execute.score,
        ):
            return await test_execution.execute_test_in_place(
                db=test_db,
                request_data=request_data,
                endpoint_id=str(db_endpoint.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                **kwargs,
            )

    execute.invoke = AsyncMock(return_value={"output": "Test response"})
    execute.penelope = MagicMock()
    execute.penelope.a_execute_test = AsyncMock(
        return_value=SimpleNamespace(model_dump=lambda mode: dict(conversation))
    )
    return execute


def _sent(run):
    return run.invoke.call_args.kwargs["input_data"]


@pytest.mark.unit
class TestExecuteTestInPlace:
    @pytest.mark.asyncio
    async def test_an_existing_single_turn_test(
        self,
        run,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
        db_status,
        db_endpoint,
        requirement,
    ):
        own = {"organization_id": test_org_id, "user_id": authenticated_user_id}
        prompt = models.Prompt(
            content="What is 2+2?",
            expected_response="4",
            language_code="en",
            status_id=db_status.id,
            **own,
        )
        test_db.add(prompt)
        test_db.flush()
        test = models.Test(
            prompt_id=prompt.id,
            requirement_id=requirement.id,
            status_id=db_status.id,
            project_id=db_endpoint.project_id,
            **own,
        )
        test_db.add(test)
        test_db.commit()
        metrics = {"accuracy": {"score": 0.95, "is_successful": True}}

        result = await run({"test_id": str(test.id)}, metrics)

        assert result == {
            "test_id": str(test.id),
            "prompt_id": str(prompt.id),
            "execution_time": ANY,
            "test_output": {"output": "Test response"},
            "test_metrics": {"execution_time": result["execution_time"], "metrics": metrics},
            "status": ResultStatus.PASS.value,
            "test_configuration": None,
        }
        assert result["execution_time"] > 0
        assert _sent(run) == {"input": "What is 2+2?"}
        assert run.score.call_args.args[-2:] == ("What is 2+2?", "4")

    @pytest.mark.asyncio
    async def test_an_existing_multi_turn_test(
        self,
        run,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
        db_status,
        db_endpoint,
        requirement,
    ):
        test_type = get_or_create_type_lookup(
            test_db, "TestType", TestType.MULTI_TURN.value, test_org_id, authenticated_user_id
        )
        test = models.Test(
            test_type_id=test_type.id,
            test_configuration={"goal": "Test goal", "max_turns": 3},
            requirement_id=requirement.id,
            status_id=db_status.id,
            project_id=db_endpoint.project_id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(test)
        test_db.commit()

        result = await run({"test_id": str(test.id)})

        assert result["test_id"] == str(test.id)
        assert result["test_configuration"] == {"goal": "Test goal", "max_turns": 3}
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    async def test_an_inline_single_turn_test(self, run, requirement):
        """Text and odd characters reach the endpoint and the judges as written."""
        content, expected = "émoji 🧪 and chars! @#$%^&*()", "测试 тест テスト"
        request = create_single_turn_request_data(
            requirement=requirement.name,
            prompt={"content": content, "expected_response": expected},
        )

        result = await run(request, {"accuracy": {"score": 0.88, "is_successful": True}})

        assert result["test_id"]
        assert result["test_output"] == {"output": "Test response"}
        assert result["status"] == ResultStatus.PASS.value
        assert _sent(run) == {"input": content}
        assert run.score.call_args.args[-2:] == (content, expected)

    @pytest.mark.asyncio
    async def test_an_inline_multi_turn_test(self, run, requirement):
        configuration = {
            "goal": "Complex multi-turn goal",
            "max_turns": 5,
            "context": {"constraints": ["Constraint 1"], "metadata": {"key": "value"}},
        }
        request = create_multi_turn_request_data(
            requirement=requirement.name, test_configuration=configuration
        )

        result = await run(request)

        asked = run.penelope.a_execute_test.call_args.kwargs
        assert {key: asked[key] for key in configuration} == configuration
        assert asked["contract"] == {"c": 1}
        assert result["prompt_id"] is None
        assert result["test_configuration"] == configuration
        assert result["test_output"]["goal_achieved"] is True
        # The goal's verdict is a metric, not part of the conversation.
        assert "metrics" not in result["test_output"]
        assert result["test_metrics"]["metrics"]["Goal Achievement"]["is_successful"] is True
        assert result["status"] == ResultStatus.PASS.value

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "request_data", [create_single_turn_request_data, create_multi_turn_request_data]
    )
    async def test_without_metrics_nothing_is_scored(self, run, requirement, request_data):
        result = await run(request_data(requirement=requirement.name), evaluate_metrics=False)

        run.score.assert_not_called()
        assert result["test_output"]
        assert result["test_metrics"] is None
        assert result["status"] == ResultStatus.ERROR.value

    @pytest.mark.asyncio
    async def test_an_unknown_test_is_refused(self, run):
        with pytest.raises(ValueError, match="Test not found"):
            await run({"test_id": str(uuid4())})

    @pytest.mark.asyncio
    async def test_an_unknown_requirement_runs_without_metrics(self, run):
        result = await run(create_single_turn_request_data(requirement="NonExistentRequirement"))

        assert result["test_output"] == {"output": "Test response"}
        assert result["test_metrics"] is None

    @pytest.mark.asyncio
    async def test_a_failed_metric_fails_the_test(self, run, requirement):
        metrics = {"accuracy": {"score": 0.3, "is_successful": False}}

        result = await run(create_single_turn_request_data(requirement=requirement.name), metrics)

        assert result["status"] == ResultStatus.FAIL.value
        assert result["test_metrics"]["metrics"] == metrics

    @pytest.mark.asyncio
    async def test_an_empty_prompt_is_sent(self, run, requirement):
        request = create_single_turn_request_data(
            requirement=requirement.name, prompt={"content": "", "expected_response": ""}
        )

        await run(request, evaluate_metrics=False)

        assert _sent(run) == {"input": ""}

    @pytest.mark.asyncio
    async def test_the_endpoint_is_called_once(self, run, requirement):
        """A client is waiting, and retry waits would outlast its request."""
        run.invoke.side_effect = ConnectionError("down")

        with pytest.raises(ConnectionError):
            await run(create_single_turn_request_data(requirement=requirement.name))

        assert run.invoke.await_count == 1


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


def _inline_test(test_type):
    return SimpleNamespace(
        id=uuid4(),
        prompt_id=None,
        test_configuration=None,
        test_type=SimpleNamespace(type_value=test_type),
    )


@pytest.mark.unit
class TestTheDatabaseStaysOffTheLoop:
    """These are psycopg calls reached from an ``async def`` handler."""

    @pytest.mark.asyncio
    async def test_reading_and_saving_run_in_worker_threads(self):
        threads = {}

        def on_thread(name, result=None):
            def called(*_args, **_kwargs):
                threads[name] = threading.get_ident()
                return result

            return called

        test = _inline_test("Multi-Turn")
        output = TestOutput({"out": 1}, traces=["trace"])
        with (
            patch(_RESOLVE_MODEL, on_thread("model", "gpt-4")),
            patch.object(
                test_execution,
                "_load_test_for_execution",
                on_thread("test", (test, str(test.id), "", "")),
            ),
            patch.object(test_execution, "_load_endpoint", on_thread("endpoint")),
            patch.object(test_execution, "prefetch_single_test", on_thread("context", MagicMock())),
            patch.object(test_execution, "build_penelope", AsyncMock()),
            patch.object(test_execution, "get_output", AsyncMock(return_value=output)),
            patch.object(test_execution, "persist_deferred_traces", on_thread("traces")),
            patch.object(
                test_execution, "signal_conversation_complete_for", on_thread("conversation")
            ),
        ):
            result = await test_execution.execute_test_in_place(
                db=MagicMock(),
                request_data={},
                endpoint_id=str(uuid4()),
                organization_id=str(uuid4()),
                user_id=str(uuid4()),
                evaluate_metrics=False,
            )

        assert result["test_id"] == str(test.id)
        assert set(threads) == {
            "model",
            "test",
            "endpoint",
            "context",
            "traces",
            "conversation",
        }
        assert threading.get_ident() not in threads.values()


@pytest.mark.unit
class TestInPlaceExecutionBuildsOnlyNeededModels:
    """`POST /tests/execute` follows the same rule as a full run (issue #2853)."""

    def _prepare(self, test_type, backends, evaluate_metrics=True, resolve=None):
        test = _inline_test(test_type)
        with (
            patch(_RESOLVE_MODEL, resolve or (lambda _db, _who, purpose, override=None: purpose)),
            patch.object(
                test_execution,
                "_load_test_for_execution",
                return_value=(test, str(test.id), "prompt", "expected"),
            ),
            patch.object(test_execution, "get_test_metrics", return_value=[MagicMock()]),
            patch.object(test_execution, "_load_endpoint"),
            patch.object(
                test_execution,
                "metric_backends",
                side_effect=lambda _db, metrics: backends if metrics else [],
            ),
            patch.object(test_execution, "prefetch_single_test") as prefetch,
        ):
            test_execution._prepare_execution(
                MagicMock(),
                {},
                str(uuid4()),
                str(uuid4()),
                str(uuid4()),
                evaluate_metrics,
                MagicMock(),
            )
        # The models the test's context is made with.
        run_models = prefetch.call_args.args[5]
        return run_models.evaluation, run_models.execution

    def test_sdk_only_single_turn_builds_no_model(self):
        assert self._prepare("Single-Turn", ["sdk"]) == (None, None)

    def test_llm_metric_builds_only_the_evaluation_model(self):
        assert self._prepare("Single-Turn", ["rhesis", "sdk"]) == ("evaluation", None)

    def test_single_turn_without_metric_evaluation_builds_no_model(self):
        assert self._prepare("Single-Turn", ["rhesis"], evaluate_metrics=False) == (None, None)

    def test_multi_turn_builds_both(self):
        assert self._prepare("Multi-Turn", ["sdk"]) == ("evaluation", "execution")

    def test_an_unbuildable_needed_model_is_reported_as_not_configured(self):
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

    @pytest.mark.asyncio
    async def test_a_finished_execution_counts_as_one(
        self, run, requirement, test_org_id, mock_dispatch_accrual
    ):
        await run(create_single_turn_request_data(requirement=requirement.name))

        mock_dispatch_accrual.assert_called_once_with(test_org_id, QuotaResource.TEST_EXECUTIONS, 1)

    @pytest.mark.asyncio
    async def test_a_failed_execution_is_not_counted(self, run, requirement, mock_dispatch_accrual):
        run.invoke.side_effect = RuntimeError("endpoint down")

        with pytest.raises(RuntimeError):
            await run(create_single_turn_request_data(requirement=requirement.name))

        mock_dispatch_accrual.assert_not_called()
