"""Unit tests for run_exploration_task and make_target_factory."""

import json
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_tool_result(success: bool = True, content: dict | None = None, error: str | None = None):
    result = MagicMock()
    result.success = success
    result.content = json.dumps(content or {"findings": {}, "conversation": [], "status": "done"})
    result.error = error
    return result


# ---------------------------------------------------------------------------
# Success path
# ---------------------------------------------------------------------------


class TestRunExplorationTaskSuccess:
    @patch("rhesis.sdk.async_utils.run_sync")
    @patch("rhesis.sdk.agents.tools.ExploreEndpointTool")
    @patch("rhesis.backend.jobs.endpoint.explore.make_target_factory")
    @patch("rhesis.backend.jobs.endpoint.explore.get_db_with_tenant_variables")
    @patch("rhesis.backend.jobs.endpoint.explore.resolve_model")
    @patch("rhesis.backend.jobs.endpoint.explore.user_crud")
    def test_returns_findings_dict(
        self,
        mock_user_crud,
        mock_get_model,
        mock_db_ctx,
        mock_make_factory,
        mock_tool_cls,
        mock_asyncio_run,
    ):
        """Successful run should return a dict containing endpoint_id and strategy."""
        from rhesis.backend.jobs.endpoint.explore import run_exploration_task

        mock_user_crud.get_user.return_value = MagicMock()
        mock_get_model.return_value = "vertex_ai/gemini-2.0-flash"
        mock_db_ctx.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_db_ctx.return_value.__exit__ = MagicMock(return_value=False)
        mock_asyncio_run.return_value = _make_tool_result(
            success=True,
            content={"findings": {"domain": "travel"}, "conversation": [], "status": "done"},
        )

        with (
            patch.object(
                run_exploration_task, "get_tenant_context", return_value=("org-1", "user-1", None)
            ),
            patch.object(run_exploration_task, "update_state"),
        ):
            result = run_exploration_task.run(endpoint_id="ep-uuid", strategy="domain_probing")

        assert result["endpoint_id"] == "ep-uuid"
        assert result["strategy"] == "domain_probing"
        assert "duration_ms" in result

    @patch("rhesis.sdk.async_utils.run_sync")
    @patch("rhesis.sdk.agents.tools.ExploreEndpointTool")
    @patch("rhesis.backend.jobs.endpoint.explore.make_target_factory")
    @patch("rhesis.backend.jobs.endpoint.explore.get_db_with_tenant_variables")
    @patch("rhesis.backend.jobs.endpoint.explore.resolve_model")
    @patch("rhesis.backend.jobs.endpoint.explore.user_crud")
    def test_update_state_called(
        self,
        mock_user_crud,
        mock_get_model,
        mock_db_ctx,
        mock_make_factory,
        mock_tool_cls,
        mock_asyncio_run,
    ):
        """update_state should be called at least twice (start + strategy PROGRESS)."""
        from rhesis.backend.jobs.endpoint.explore import run_exploration_task

        mock_user_crud.get_user.return_value = MagicMock()
        mock_get_model.return_value = "vertex_ai/gemini-2.0-flash"
        mock_db_ctx.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_db_ctx.return_value.__exit__ = MagicMock(return_value=False)
        mock_asyncio_run.return_value = _make_tool_result(success=True)

        mock_update_state = MagicMock()
        with (
            patch.object(
                run_exploration_task, "get_tenant_context", return_value=("org-1", "user-1", None)
            ),
            patch.object(run_exploration_task, "update_state", mock_update_state),
        ):
            run_exploration_task.run(endpoint_id="ep-uuid", strategy="capability_mapping")

        assert mock_update_state.call_count >= 2


# ---------------------------------------------------------------------------
# Failure path
# ---------------------------------------------------------------------------


class TestRunExplorationTaskFailure:
    @patch("rhesis.sdk.async_utils.run_sync")
    @patch("rhesis.sdk.agents.tools.ExploreEndpointTool")
    @patch("rhesis.backend.jobs.endpoint.explore.make_target_factory")
    @patch("rhesis.backend.jobs.endpoint.explore.get_db_with_tenant_variables")
    @patch("rhesis.backend.jobs.endpoint.explore.resolve_model")
    @patch("rhesis.backend.jobs.endpoint.explore.user_crud")
    def test_raises_on_tool_failure(
        self,
        mock_user_crud,
        mock_get_model,
        mock_db_ctx,
        mock_make_factory,
        mock_tool_cls,
        mock_asyncio_run,
    ):
        """When ExploreEndpointTool reports failure, task should raise RuntimeError."""
        from rhesis.backend.jobs.endpoint.explore import run_exploration_task

        mock_user_crud.get_user.return_value = MagicMock()
        mock_get_model.return_value = "vertex_ai/gemini-2.0-flash"
        mock_db_ctx.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_db_ctx.return_value.__exit__ = MagicMock(return_value=False)
        mock_asyncio_run.return_value = _make_tool_result(
            success=False, error="Endpoint unreachable"
        )

        with (
            patch.object(
                run_exploration_task, "get_tenant_context", return_value=("org-1", "user-1", None)
            ),
            patch.object(run_exploration_task, "update_state"),
        ):
            with pytest.raises(RuntimeError, match="Endpoint unreachable"):
                run_exploration_task.run(endpoint_id="ep-uuid", strategy="domain_probing")

    @patch("rhesis.backend.jobs.endpoint.explore.get_db_with_tenant_variables")
    @patch("rhesis.backend.jobs.endpoint.explore.user_crud")
    def test_raises_when_user_not_found(self, mock_user_crud, mock_db_ctx):
        """Task should raise when the user cannot be resolved."""
        from rhesis.backend.jobs.endpoint.explore import run_exploration_task

        mock_user_crud.get_user.return_value = None
        mock_db_ctx.return_value.__enter__ = MagicMock(return_value=MagicMock())
        mock_db_ctx.return_value.__exit__ = MagicMock(return_value=False)

        with (
            patch.object(
                run_exploration_task, "get_tenant_context", return_value=("org-1", "user-1", None)
            ),
            patch.object(run_exploration_task, "update_state"),
        ):
            with pytest.raises(RuntimeError, match="User .* not found"):
                run_exploration_task.run(endpoint_id="ep-uuid", strategy="domain_probing")


# ---------------------------------------------------------------------------
# make_target_factory
# ---------------------------------------------------------------------------


class TestMakeTargetFactory:
    def test_factory_creates_backend_endpoint_target(self):
        """make_target_factory loads the endpoint and builds a target around it."""
        from unittest.mock import patch
        from uuid import UUID

        from rhesis.backend.jobs.endpoint.target import make_target_factory
        from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

        endpoint_id = "3a51f7ae-f7b2-4ff4-8454-9e8f4826afa1"
        mock_db = MagicMock()
        endpoint = MagicMock()
        with (
            patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint) as get,
            patch.object(BackendEndpointTarget, "__init__", return_value=None) as mock_init,
        ):
            # The factory binds get_endpoint when it is made.
            factory = make_target_factory(org_id="org-1", user_id="user-1", db=mock_db)
            assert callable(factory)
            factory(endpoint_id)

        get.assert_called_once_with(mock_db, UUID(endpoint_id), "org-1", None)
        mock_init.assert_called_once_with(
            endpoint=endpoint,
            organization_id="org-1",
            user_id="user-1",
            project_id=None,
            raise_transient=False,
            trace_db=mock_db,
        )

    def test_a_missing_endpoint_raises(self):
        from unittest.mock import patch

        from rhesis.backend.jobs.endpoint.target import make_target_factory

        with patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=None):
            factory = make_target_factory(org_id="org-1", user_id="user-1", db=MagicMock())
            with pytest.raises(ValueError, match="not found"):
                factory("3a51f7ae-f7b2-4ff4-8454-9e8f4826afa1")
