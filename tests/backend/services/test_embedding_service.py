"""Tests for EmbeddingService with async/sync orchestration."""

import inspect
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestType
from rhesis.backend.app.models import (
    Category,
    Prompt,
    Requirement,
    Test,
    Topic,
    TypeLookup,
    mixins,
)
from rhesis.backend.app.models.enums import ModelType
from rhesis.backend.app.services.embedding.services import EmbeddingService
from rhesis.backend.jobs.embedding import generate_embedding_task


def _entities(n: int) -> list[dict[str, str]]:
    return [
        {"entity_type": "Test", "entity_id": str(uuid.uuid4()), "searchable_text": f"text {i}"}
        for i in range(n)
    ]


@pytest.fixture
def embedding_model(test_db: Session, test_org_id: str, authenticated_user_id: str, db_status):
    """Create an embedding model for testing."""
    from rhesis.backend.app.models.type_lookup import TypeLookup

    provider_type = (
        test_db.query(TypeLookup)
        .filter(
            TypeLookup.type_value == "openai",
            TypeLookup.organization_id == test_org_id,
        )
        .first()
    )

    if not provider_type:
        provider_type = TypeLookup(
            type_name="ProviderType",
            type_value="openai",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(provider_type)
        test_db.commit()
        test_db.refresh(provider_type)

    model = models.Model(
        name="Test Embedding Model",
        model_name="text-embedding-3-small",
        model_type=ModelType.EMBEDDING.value,
        key="test-api-key",
        dimension=768,
        provider_type_id=provider_type.id,
        status_id=db_status.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        owner_id=authenticated_user_id,
    )
    test_db.add(model)
    test_db.commit()
    test_db.refresh(model)
    return model


@pytest.fixture
def test_entity(
    test_db: Session,
    test_org_id: str,
    authenticated_user_id: str,
    db_status,
):
    """Create a test entity that implements to_searchable_text."""

    # Create TypeLookup entries
    single_turn_type = TypeLookup(
        type_name="TestType",
        type_value=TestType.SINGLE_TURN,
        description="Single request-response test type",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(single_turn_type)
    test_db.flush()
    test_db.refresh(single_turn_type)

    # Create Topic
    topic = Topic(
        name="Test Topic",
        description="A test topic",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        status_id=db_status.id,
        entity_type_id=single_turn_type.id,
    )
    test_db.add(topic)
    test_db.flush()
    test_db.refresh(topic)

    # Create Requirement
    requirement = Requirement(
        name="Test Requirement",
        description="A test requirement",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        status_id=db_status.id,
    )
    test_db.add(requirement)
    test_db.flush()
    test_db.refresh(requirement)

    # Create Category
    category = Category(
        name="Test Category",
        description="A test category",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        status_id=db_status.id,
        entity_type_id=single_turn_type.id,
    )
    test_db.add(category)
    test_db.flush()
    test_db.refresh(category)

    prompt = Prompt(
        content="What is the capital of France?",
        expected_response="Paris",
        language_code="en-US",
        status_id=db_status.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(prompt)
    test_db.commit()
    test_db.refresh(prompt)

    test = Test(
        prompt_id=prompt.id,
        test_type_id=single_turn_type.id,
        topic_id=topic.id,
        requirement_id=requirement.id,
        category_id=category.id,
        status_id=db_status.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(test)
    test_db.flush()
    test_db.refresh(test)
    return test


@pytest.fixture
def user_with_embedding_model(test_db: Session, db_user, embedding_model):
    """Create a user with embedding model configured in settings."""
    db_user.settings.update({"models": {"embedding": {"model_id": str(embedding_model.id)}}})
    test_db.commit()
    test_db.refresh(db_user)
    return db_user


@pytest.mark.unit
class TestEmbeddingService:
    """Test EmbeddingService async/sync orchestration."""

    def test_init(self, test_db):
        """Test service initialization."""
        service = EmbeddingService(test_db)
        assert service.db == test_db

    @patch("rhesis.backend.app.services.embedding.generator.EmbeddingGenerator")
    def test_execute_sync(
        self,
        mock_generator_class,
        test_db,
        test_entity,
        embedding_model,
        db_user,
    ):
        """Test synchronous execution."""
        mock_generator = Mock()
        mock_generator.generate.return_value = {"status": "success", "embedding_id": "test-id"}
        mock_generator_class.return_value = mock_generator

        service = EmbeddingService(test_db)
        service._execute_sync(
            str(embedding_model.id),
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(db_user.id),
            organization_id=str(db_user.organization_id),
        )

        mock_generator.generate.assert_called_once_with(
            entity_id=str(test_entity.id),
            entity_type="Test",
            organization_id=str(db_user.organization_id),
            user_id=str(db_user.id),
            model_id=str(embedding_model.id),
            searchable_text=test_entity.to_searchable_text(),
            entity=None,
        )

    @patch("rhesis.backend.app.services.embedding.services.launch_job")
    @patch("rhesis.backend.app.services.embedding.services.generate_embedding_task")
    def test_enqueue_async(
        self,
        mock_task,
        mock_launcher,
        test_db,
        test_entity,
        embedding_model,
        db_user,
    ):
        """Test asynchronous task enqueuing."""
        service = EmbeddingService(test_db)
        service._enqueue_async(
            str(embedding_model.id),
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(db_user.id),
            organization_id=str(db_user.organization_id),
        )

        mock_launcher.assert_called_once()
        # Task args go positionally; the same-named kwargs are launch_job's job-row link.
        assert mock_launcher.call_args.args == (mock_task, str(test_entity.id), "Test")
        call_kw = mock_launcher.call_args.kwargs
        assert call_kw["entity_id"] == str(test_entity.id)
        assert call_kw["entity_type"] == "Test"
        assert call_kw["model_id"] == str(embedding_model.id)
        assert call_kw["searchable_text"] == test_entity.to_searchable_text()
        assert str(call_kw["current_user"].id) == str(db_user.id)
        assert str(call_kw["current_user"].organization_id) == str(db_user.organization_id)

    @patch.object(generate_embedding_task, "apply_async")
    def test_enqueue_async_dispatches_arguments_the_task_accepts(
        self,
        mock_apply_async,
        test_db,
        test_entity,
        embedding_model,
        db_user,
    ):
        """Through the real launch_job: the Celery task must receive entity_id and entity_type.

        Regression: they used to be passed as task kwargs, launch_job swallowed them as its
        own tracking parameters, and every embedding fell back to synchronous generation with
        "missing 2 required positional arguments".
        """
        service = EmbeddingService(test_db)
        service._enqueue_async(
            str(embedding_model.id),
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(db_user.id),
            organization_id=str(db_user.organization_id),
        )

        mock_apply_async.assert_called_once()
        dispatch = mock_apply_async.call_args.kwargs
        assert dispatch["args"] == (str(test_entity.id), "Test")
        assert dispatch["kwargs"] == {
            "model_id": str(embedding_model.id),
            "searchable_text": test_entity.to_searchable_text(),
        }
        assert dispatch["headers"]["user_id"] == str(db_user.id)
        assert dispatch["headers"]["organization_id"] == str(db_user.organization_id)
        # Raises TypeError if what was dispatched does not fit the task's signature.
        inspect.signature(generate_embedding_task.run).bind(*dispatch["args"], **dispatch["kwargs"])

    def test_resolve_model_id_explicit(self, test_db, embedding_model, authenticated_user_id):
        """Test resolving model ID when explicitly provided."""
        service = EmbeddingService(test_db)

        result = service.resolve_model_id(authenticated_user_id, str(embedding_model.id))

        assert result == str(embedding_model.id)

    def test_resolve_model_id_from_user_settings(
        self, test_db, user_with_embedding_model, embedding_model
    ):
        """Test resolving model ID from user settings."""
        service = EmbeddingService(test_db)

        result = service.resolve_model_id(str(user_with_embedding_model.id), None)

        assert result == str(embedding_model.id)

    def test_resolve_model_id_no_model_configured(self, test_db, db_user):
        """Test error when no embedding model is configured."""
        service = EmbeddingService(test_db)

        with pytest.raises(ValueError, match="No embedding model found"):
            service.resolve_model_id(str(db_user.id), None)

    def test_resolve_model_id_user_not_found(self, test_db):
        """Test error when user is not found."""
        service = EmbeddingService(test_db)

        with pytest.raises(ValueError, match="No embedding model found"):
            service.resolve_model_id("00000000-0000-0000-0000-000000000000", None)

    @patch.object(EmbeddingService, "_execute_sync")
    @patch.object(EmbeddingService, "_enqueue_async")
    def test_enqueue_embedding_sync_fallback(
        self,
        mock_enqueue,
        mock_execute,
        test_db,
        test_entity,
        user_with_embedding_model,
    ):
        """Test enqueue_embedding with sync fallback when broker is unreachable."""
        mock_enqueue.side_effect = ConnectionError("Broker unavailable")
        mock_execute.return_value = {"status": "success"}

        test_entity.user_id = user_with_embedding_model.id
        test_db.commit()

        mock_execute.reset_mock()
        mock_enqueue.reset_mock()

        service = EmbeddingService(test_db)
        result = service.enqueue_embedding(
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(user_with_embedding_model.id),
            organization_id=str(test_entity.organization_id),
        )

        assert result is False
        mock_execute.assert_called_once()
        mock_enqueue.assert_called_once()

    @patch.object(EmbeddingService, "_execute_sync")
    @patch.object(EmbeddingService, "_enqueue_async")
    def test_enqueue_embedding_async_success(
        self,
        mock_enqueue,
        mock_execute,
        test_db,
        test_entity,
        user_with_embedding_model,
    ):
        """Test enqueue_embedding with async execution (default path)."""
        test_entity.user_id = user_with_embedding_model.id
        test_db.commit()

        mock_execute.reset_mock()
        mock_enqueue.reset_mock()

        service = EmbeddingService(test_db)
        result = service.enqueue_embedding(
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(user_with_embedding_model.id),
            organization_id=str(test_entity.organization_id),
        )

        assert result is True
        mock_enqueue.assert_called_once()
        mock_execute.assert_not_called()

    @patch.object(EmbeddingService, "_execute_sync")
    @patch.object(EmbeddingService, "_enqueue_async")
    def test_enqueue_embedding_async_fallback_to_sync(
        self,
        mock_enqueue,
        mock_execute,
        test_db,
        test_entity,
        user_with_embedding_model,
    ):
        """Test enqueue_embedding falls back to sync when async fails."""
        mock_enqueue.side_effect = Exception("Celery error")
        mock_execute.return_value = {"status": "success"}

        test_entity.user_id = user_with_embedding_model.id
        test_db.commit()

        mock_execute.reset_mock()
        mock_enqueue.reset_mock()

        service = EmbeddingService(test_db)
        result = service.enqueue_embedding(
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(user_with_embedding_model.id),
            organization_id=str(test_entity.organization_id),
        )

        assert result is False
        mock_enqueue.assert_called_once()
        mock_execute.assert_called_once()

    @patch.object(EmbeddingService, "resolve_model_id")
    def test_enqueue_embedding_handles_exception(
        self,
        mock_resolve,
        test_db,
        test_entity,
        db_user,
    ):
        """Test enqueue_embedding handles exceptions gracefully."""
        mock_resolve.side_effect = ValueError("No model found")

        service = EmbeddingService(test_db)
        result = service.enqueue_embedding(
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(db_user.id),
            organization_id=str(test_entity.organization_id),
        )

        assert result is False

    @patch.object(EmbeddingService, "_execute_sync")
    @patch.object(EmbeddingService, "_enqueue_async")
    def test_enqueue_embedding_after_test_entity_has_user_id(
        self,
        mock_enqueue,
        mock_execute,
        test_db,
        test_entity,
        user_with_embedding_model,
    ):
        """enqueue_embedding works when Test row has user_id set (listeners reset mocks)."""
        mock_enqueue.side_effect = ConnectionError("Broker unavailable")
        mock_execute.return_value = {"status": "success"}

        test_entity.user_id = user_with_embedding_model.id
        test_db.commit()

        mock_execute.reset_mock()
        mock_enqueue.reset_mock()

        service = EmbeddingService(test_db)
        result = service.enqueue_embedding(
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(user_with_embedding_model.id),
            organization_id=str(test_entity.organization_id),
        )

        assert result is False
        mock_execute.assert_called_once()

    @patch.object(EmbeddingService, "_enqueue_async")
    def test_enqueue_many_checks_the_model_once(
        self, mock_enqueue, test_db, user_with_embedding_model
    ):
        service = EmbeddingService(test_db)
        entities = _entities(5)

        with patch.object(service, "_usable_model_id", wraps=service._usable_model_id) as check:
            queued = service.enqueue_embeddings(
                entities,
                user_id=str(user_with_embedding_model.id),
                organization_id=str(user_with_embedding_model.organization_id),
            )

        assert queued == 5
        assert check.call_count == 1
        assert [c.kwargs["entity_id"] for c in mock_enqueue.call_args_list] == [
            e["entity_id"] for e in entities
        ]

    @patch.object(EmbeddingService, "_execute_sync")
    @patch.object(EmbeddingService, "_enqueue_async")
    def test_one_failing_entity_does_not_stop_the_rest(
        self, mock_enqueue, mock_execute, test_db, user_with_embedding_model
    ):
        mock_enqueue.side_effect = [None, ConnectionError("Broker unavailable"), None]
        # A real database error: without a rollback the session is unusable afterwards.
        mock_execute.side_effect = lambda *a, **k: test_db.execute(text("SELECT 1 / 0"))

        queued = EmbeddingService(test_db).enqueue_embeddings(
            _entities(3),
            user_id=str(user_with_embedding_model.id),
            organization_id=str(user_with_embedding_model.organization_id),
        )

        assert queued == 2
        assert test_db.execute(text("SELECT 1")).scalar() == 1

    @patch.object(EmbeddingService, "_execute_sync")
    @patch.object(EmbeddingService, "_enqueue_async", side_effect=ConnectionError("down"))
    def test_a_failure_keeps_what_the_fallback_already_wrote(
        self, _enqueue, mock_execute, test_db, user_with_embedding_model
    ):
        """With no broker each embedding is written here, on the one shared session."""
        user_id = str(user_with_embedding_model.id)
        organization_id = str(user_with_embedding_model.organization_id)
        name = f"written-{uuid.uuid4()}"

        def write_then_fail(*_args, **_kwargs):
            if mock_execute.call_count == 1:
                test_db.add(models.Tag(name=name, organization_id=organization_id))
                test_db.flush()
            else:
                test_db.execute(text("SELECT 1 / 0"))

        mock_execute.side_effect = write_then_fail

        EmbeddingService(test_db).enqueue_embeddings(
            _entities(2), user_id=user_id, organization_id=organization_id
        )

        assert mock_execute.call_count == 2
        assert test_db.query(models.Tag).filter_by(name=name).count() == 1


@pytest.mark.unit
class TestDeferredEmbeddings:
    """What the ``after_commit`` listener does with the rows a commit saved."""

    def test_one_session_per_tenant(self, test_db):
        """An import saves thousands of rows in one commit; it used to open one for each."""
        jobs = [
            {**entity, "organization_id": "org", "user_id": user, "project_id": project}
            for user, project in (("ann", None), ("bo", "p1"))
            for entity in _entities(4)
        ]
        committed = SimpleNamespace(info={mixins._PENDING_EMBEDDING_JOBS_KEY: jobs})
        sessions = []

        @contextmanager
        def open_session(*tenant):
            sessions.append(tenant)
            yield test_db

        with (
            patch("rhesis.backend.app.database.get_db_with_tenant_variables", open_session),
            patch.object(EmbeddingService, "enqueue_embeddings", return_value=4) as enqueue,
        ):
            mixins._process_pending_embedding_jobs(committed)

        assert sessions == [("org", "ann", ""), ("org", "bo", "p1")]
        assert [c.args[0] for c in enqueue.call_args_list] == [jobs[:4], jobs[4:]]
        assert committed.info == {}


@pytest.mark.unit
class TestEmbeddingServiceIntegration:
    """Integration tests for EmbeddingService with real generator."""

    @patch("rhesis.backend.app.utils.user_model_utils.get_model")
    @patch.object(EmbeddingService, "_enqueue_async")
    def test_full_sync_flow(
        self,
        mock_enqueue,
        mock_get_model,
        test_db,
        test_entity,
        user_with_embedding_model,
    ):
        """Test complete sync flow with real generator."""
        mock_enqueue.side_effect = ConnectionError("Broker unavailable")

        mock_embedder = Mock()
        mock_embedder.generate.return_value = [0.1] * 768
        mock_get_model.return_value = mock_embedder

        test_entity.user_id = user_with_embedding_model.id
        test_db.commit()

        service = EmbeddingService(test_db)
        result = service.enqueue_embedding(
            entity_type="Test",
            entity_id=str(test_entity.id),
            searchable_text=test_entity.to_searchable_text(),
            user_id=str(user_with_embedding_model.id),
            organization_id=str(test_entity.organization_id),
        )

        assert result is False

        embeddings = (
            test_db.query(models.Embedding)
            .filter_by(entity_id=str(test_entity.id), entity_type="Test")
            .all()
        )
        assert len(embeddings) == 1
        assert embeddings[0].dimension == 768
        assert len(embeddings[0].embedding) == 768
