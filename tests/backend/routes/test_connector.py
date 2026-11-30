"""
Tests for connector router in rhesis.backend.app.routers.connector

This module tests the WebSocket connector endpoints including:
- WebSocket connection lifecycle
- Authentication and validation
- Message handling
- HTTP endpoints (trigger, status, trace)
"""

import json
import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import HTTPException, status
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from rhesis.backend.app.models.execution_trace import ExecutionTrace
from tests.backend.fixtures.rls import scope_to_project

# A valid, stable project UUID used across trigger tests.
_TEST_PROJECT_ID = str(uuid.uuid4())

# Path to the membership guard so tests can bypass it when they are
# exercising connection-manager behaviour rather than authorization.
_MEMBERSHIP_GUARD = "rhesis.backend.app.routers.connector._assert_project_membership"
# Authorization parses the path project as a UUID, so status lookups need one.
_STATUS_PROJECT_ID = "6f1c0a52-3c1e-4d2b-9a57-0f8e2b7d4c11"


@pytest.fixture
def seeded_project(test_db, test_org_id, authenticated_user_id):
    """Real project row (plus the API user's membership) so persisted
    execution traces satisfy the FK and the real membership guard."""

    from rhesis.backend.app import models

    project = models.Project(
        name=f"Connector Trace Project {uuid.uuid4().hex[:8]}",
        organization_id=uuid.UUID(test_org_id),
    )
    test_db.add(project)
    test_db.flush()

    scope_to_project(test_db, project.id)

    test_db.add(
        models.ProjectMembership(
            project_id=project.id,
            user_id=uuid.UUID(authenticated_user_id),
            organization_id=uuid.UUID(test_org_id),
        )
    )
    test_db.flush()
    yield project
    test_db.rollback()


@pytest.fixture
def shared_tenant_session(test_db):
    """Route the connector's tenant session at the shared test session.

    ``receive_trace`` opens its own session via ``get_db_with_tenant_variables``
    (a direct call, not a FastAPI dependency), so from a separate connection it
    cannot see ``test_db``'s uncommitted fixture rows (seeded project +
    membership). Sharing the session keeps everything inside ``test_db``'s
    outer transaction, which still rolls back at teardown. Same seam as
    ``mock_db_context`` below.
    """
    with patch("rhesis.backend.app.routers.connector.get_db_with_tenant_variables") as mock_db:
        mock_db.return_value.__enter__ = Mock(return_value=test_db)
        mock_db.return_value.__exit__ = Mock(return_value=None)
        yield test_db


@pytest.mark.integration
class TestConnectorWebSocket:
    """Test WebSocket connector functionality"""

    @pytest.fixture
    def mock_connection_manager(self):
        """Mock the connection_manager"""
        with patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr:
            mock_mgr.connect = AsyncMock()
            mock_mgr.disconnect = Mock()
            mock_mgr.handle_message = AsyncMock(return_value={"type": "ack", "status": "ok"})
            mock_mgr.is_connected = AsyncMock(return_value=True)
            mock_mgr.send_test_request = AsyncMock(return_value=True)
            mock_mgr.get_connection_status = Mock()
            yield mock_mgr

    @pytest.fixture
    def mock_authenticate_websocket(self):
        """Mock WebSocket authentication"""
        with patch("rhesis.backend.app.routers.connector.authenticate_websocket") as mock_auth:
            # Create a mock user
            mock_user = Mock()
            mock_user.id = uuid.uuid4()
            mock_user.organization_id = uuid.uuid4()
            mock_user.email = "test@example.com"
            mock_auth.return_value = (mock_user, Mock(token_project_id=None))
            yield mock_auth

    @pytest.fixture
    def mock_db_context(self):
        """Mock database context manager"""
        with patch("rhesis.backend.app.routers.connector.get_db_with_tenant_variables") as mock_db:
            mock_session = Mock()
            mock_db.return_value.__enter__ = Mock(return_value=mock_session)
            mock_db.return_value.__exit__ = Mock(return_value=None)
            yield mock_db

    def test_websocket_connection_authentication_failure(self, authenticated_client: TestClient):
        """Test WebSocket connection with authentication failure"""
        with patch("rhesis.backend.app.routers.connector.authenticate_websocket") as mock_auth:
            mock_auth.side_effect = HTTPException(status_code=401, detail="Invalid token")

            with pytest.raises(WebSocketDisconnect):  # WebSocket will raise on auth failure
                with authenticated_client.websocket_connect(
                    "/connector/ws",
                    headers={
                        "x-rhesis-project": "test-project",
                        "x-rhesis-environment": "development",
                    },
                ):
                    pass

    def test_key_without_a_project_is_closed(
        self, authenticated_client: TestClient, mock_connection_manager, mock_authenticate_websocket
    ):
        """An org-wide API key can't run a connector: closed with 1008 before anything else."""
        from rhesis.backend.app.services.connector.manager import NO_PROJECT_REASON

        with authenticated_client.websocket_connect("/connector/ws") as ws:
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()

        assert closed.value.code == 1008
        assert closed.value.reason == NO_PROJECT_REASON
        mock_connection_manager.connect.assert_not_awaited()

    def test_connected_names_the_keys_project_and_rejection_closes(
        self, authenticated_client: TestClient, mock_connection_manager, mock_authenticate_websocket
    ):
        from rhesis.backend.app.services.connector.manager import (
            PROJECT_MISMATCH_REASON,
            RegistrationRejected,
        )

        project_id = uuid.uuid4()
        user, _ = mock_authenticate_websocket.return_value
        mock_authenticate_websocket.return_value = (user, Mock(token_project_id=project_id))
        mock_connection_manager.handle_message = AsyncMock(
            side_effect=RegistrationRejected(PROJECT_MISMATCH_REASON)
        )

        with authenticated_client.websocket_connect("/connector/ws") as ws:
            assert ws.receive_json()["project_id"] == str(project_id)
            ws.send_text(json.dumps({"type": "register", "project_id": str(uuid.uuid4())}))
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()

        assert closed.value.code == 1008
        assert closed.value.reason == PROJECT_MISMATCH_REASON


@pytest.mark.integration
class TestConnectorHTTPEndpoints:
    """Test HTTP connector endpoints"""

    def test_trigger_test_success(self, authenticated_client: TestClient):
        """Test successful test trigger"""
        with (
            patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr,
            patch(_MEMBERSHIP_GUARD),
        ):
            mock_mgr.has_local_route = Mock(return_value=True)
            mock_mgr.send_test_request = AsyncMock(return_value=True)

            response = authenticated_client.post(
                "/connector/trigger",
                json={
                    "project_id": _TEST_PROJECT_ID,
                    "environment": "development",
                    "function_name": "test_func",
                    "inputs": {"param": "value"},
                },
            )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["success"] is True
            assert "test_run_id" in data
            assert data["test_run_id"].startswith("test_")
            assert "test_func" in data["message"]

    def test_trigger_test_not_connected(self, authenticated_client: TestClient):
        """Test test trigger when project not connected"""
        with (
            patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr,
            patch(_MEMBERSHIP_GUARD),
        ):
            mock_mgr.has_local_route = Mock(return_value=False)

            response = authenticated_client.post(
                "/connector/trigger",
                json={
                    "project_id": _TEST_PROJECT_ID,
                    "environment": "development",
                    "function_name": "test_func",
                    "inputs": {},
                },
            )

            assert response.status_code == status.HTTP_404_NOT_FOUND
            data = response.json()
            assert "not connected" in data["detail"].lower()

    def test_trigger_test_send_failure(self, authenticated_client: TestClient):
        """Test test trigger when sending fails"""
        with (
            patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr,
            patch(_MEMBERSHIP_GUARD),
        ):
            mock_mgr.has_local_route = Mock(return_value=True)
            mock_mgr.send_test_request = AsyncMock(return_value=False)

            response = authenticated_client.post(
                "/connector/trigger",
                json={
                    "project_id": _TEST_PROJECT_ID,
                    "environment": "development",
                    "function_name": "test_func",
                    "inputs": {},
                },
            )

            assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
            data = response.json()
            # A deliberate, secret-free message (PublicHTTPException) reaches the
            # caller unmasked -- their SDK client dropped the request.
            assert "failed" in data["detail"].lower()
            assert data["error_id"]

    def test_trigger_test_project_not_a_member(self, authenticated_client: TestClient):
        """Test trigger when the user is not a member of the requested project.

        The authenticated test user has no membership for this random project,
        so the membership guard denies access with 403 (matching the project
        isolation model used elsewhere).
        """
        response = authenticated_client.post(
            "/connector/trigger",
            json={
                "project_id": _TEST_PROJECT_ID,
                "environment": "development",
                "function_name": "test_func",
                "inputs": {},
            },
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert "not a member" in response.json()["detail"].lower()

    def test_trigger_test_invalid_project_id(self, authenticated_client: TestClient):
        """Test trigger with a non-UUID project_id returns 400"""
        response = authenticated_client.post(
            "/connector/trigger",
            json={
                "project_id": "not-a-uuid",
                "environment": "development",
                "function_name": "test_func",
                "inputs": {},
            },
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_get_status_success(self, authenticated_client: TestClient):
        """Test getting connection status"""
        from rhesis.backend.app.services.connector.schemas import ConnectionStatus, FunctionMetadata

        mock_status = ConnectionStatus(
            project_id=_STATUS_PROJECT_ID,
            environment="development",
            connected=True,
            functions=[
                FunctionMetadata(
                    name="test_func",
                    parameters={"param1": {"type": "string"}},
                    return_type="string",
                    metadata={},
                )
            ],
        )

        with (
            patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr,
            patch(_MEMBERSHIP_GUARD),
        ):
            mock_mgr.get_connection_status = Mock(return_value=mock_status)

            response = authenticated_client.get(
                f"/connector/status/{_STATUS_PROJECT_ID}", params={"environment": "development"}
            )

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["project_id"] == _STATUS_PROJECT_ID
            assert data["environment"] == "development"
            assert data["connected"] is True
            assert len(data["functions"]) == 1
            assert data["functions"][0]["name"] == "test_func"

    def test_get_status_default_environment(self, authenticated_client: TestClient):
        """Test getting connection status with default environment"""
        from rhesis.backend.app.services.connector.schemas import ConnectionStatus

        mock_status = ConnectionStatus(
            project_id=_STATUS_PROJECT_ID,
            environment="development",
            connected=False,
            functions=[],
        )

        with (
            patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr,
            patch(_MEMBERSHIP_GUARD),
        ):
            mock_mgr.get_connection_status = Mock(return_value=mock_status)

            response = authenticated_client.get(f"/connector/status/{_STATUS_PROJECT_ID}")

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["environment"] == "development"  # Default environment

    def test_receive_trace_success(
        self, authenticated_client: TestClient, seeded_project, shared_tenant_session
    ):
        """Test receiving execution trace (legacy endpoint for connector traces)"""
        trace_data = {
            "project_id": str(seeded_project.id),
            "environment": "development",
            "function_name": "test_func",
            "status": "success",
            "duration_ms": 123.45,
            "inputs": {"param": "value"},
            "output": "success result",
            "error": None,
            "timestamp": 1704067200.0,  # Unix timestamp
        }

        with patch(_MEMBERSHIP_GUARD):
            response = authenticated_client.post("/connector/trace", json=trace_data)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"

    def test_receive_trace_with_error(
        self, authenticated_client: TestClient, seeded_project, shared_tenant_session
    ):
        """Test receiving execution trace with error (legacy endpoint)"""
        trace_data = {
            "project_id": str(seeded_project.id),
            "environment": "development",
            "function_name": "test_func",
            "status": "error",
            "duration_ms": 100.0,
            "inputs": {"param": "value"},
            "output": None,
            "error": "Something went wrong",
            "timestamp": 1704067200.0,  # Unix timestamp
        }

        with patch(_MEMBERSHIP_GUARD):
            response = authenticated_client.post("/connector/trace", json=trace_data)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"

    def test_receive_trace_with_long_output(
        self, authenticated_client: TestClient, seeded_project, shared_tenant_session
    ):
        """Test receiving execution trace with long output (legacy endpoint)"""
        trace_data = {
            "project_id": str(seeded_project.id),
            "environment": "development",
            "function_name": "test_func",
            "status": "success",
            "duration_ms": 50.0,
            "inputs": {},
            "output": "x" * 1000,  # Long output
            "error": None,
            "timestamp": 1704067200.0,  # Unix timestamp
        }

        with patch(_MEMBERSHIP_GUARD):
            response = authenticated_client.post("/connector/trace", json=trace_data)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"

    def test_receive_trace_persists_record(
        self,
        authenticated_client: TestClient,
        test_db,
        seeded_project,
        test_org_id,
        shared_tenant_session,
    ):
        """Trace is persisted and its id returned, not just logged."""
        trace_data = {
            "project_id": str(seeded_project.id),
            "environment": "development",
            "function_name": "test_func",
            "status": "success",
            "duration_ms": 123.45,
            "inputs": {"param": "value"},
            "output": "success result",
            "error": None,
            "timestamp": 1704067200.0,  # 2024-01-01T00:00:00Z
        }

        response = authenticated_client.post("/connector/trace", json=trace_data)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["status"] == "received"
        assert data["trace_id"]

        record = (
            test_db.query(ExecutionTrace)
            .filter(ExecutionTrace.id == uuid.UUID(data["trace_id"]))
            .one()
        )
        assert record.project_id == seeded_project.id
        assert record.organization_id == uuid.UUID(test_org_id)
        assert record.function_name == "test_func"
        assert record.inputs == {"param": "value"}
        assert record.output == "success result"
        assert record.duration_ms == pytest.approx(123.45)
        assert record.status == "success"
        assert record.executed_at == datetime(2024, 1, 1, tzinfo=timezone.utc)

    def test_receive_trace_persists_error(
        self, authenticated_client: TestClient, test_db, seeded_project, shared_tenant_session
    ):
        """Error traces persist the error payload too."""
        trace_data = {
            "project_id": str(seeded_project.id),
            "environment": "staging",
            "function_name": "boom_func",
            "status": "error",
            "duration_ms": 5.0,
            "inputs": {},
            "output": None,
            "error": "Something went wrong",
            "timestamp": 1704067200.0,
        }

        response = authenticated_client.post("/connector/trace", json=trace_data)

        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        record = test_db.query(ExecutionTrace).filter_by(id=uuid.UUID(data["trace_id"])).one()
        assert record.status == "error"
        assert record.error == "Something went wrong"
        assert record.environment == "staging"

    def test_receive_trace_persists_through_real_tenant_session(
        self,
        real_commit_client,
        real_commit_test_db,
        test_org_id,
        authenticated_user_id,
        rhesis_api_key,
    ):
        """RLS fail-closed path: the endpoint's own session persists the trace.

        Unlike the tests above (which share ``test_db``'s session via
        ``shared_tenant_session`` and therefore never set the RLS GUCs), this
        goes through the real ``get_db_with_tenant_variables`` on a separate
        connection, so ``project_isolation`` actually enforces the scope. Rows
        are really committed and cleaned up explicitly (see
        ``real_commit_test_db``).
        """
        from rhesis.backend.app import models

        # real_commit_client (unlike authenticated_client) carries no auth
        # header, so set the session bearer token explicitly.
        real_commit_client.headers.update({"Authorization": f"Bearer {rhesis_api_key}"})

        project = models.Project(
            name=f"Connector Trace RLS Project {uuid.uuid4().hex[:8]}",
            organization_id=uuid.UUID(test_org_id),
        )
        real_commit_test_db.add(project)
        real_commit_test_db.flush()
        real_commit_test_db.add(
            models.ProjectMembership(
                project_id=project.id,
                user_id=uuid.UUID(authenticated_user_id),
                organization_id=uuid.UUID(test_org_id),
            )
        )
        real_commit_test_db.commit()
        try:
            trace_data = {
                "project_id": str(project.id),
                "environment": "development",
                "function_name": "rls_probe_func",
                "status": "success",
                "duration_ms": 7.5,
                "inputs": {"param": "value"},
                "output": "ok",
                "error": None,
                "timestamp": 1704067200.0,
            }

            response = real_commit_client.post("/connector/trace", json=trace_data)

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["status"] == "received"
            assert data["trace_id"]

            real_commit_test_db.expire_all()
            scope_to_project(real_commit_test_db, project.id)
            record = (
                real_commit_test_db.query(ExecutionTrace)
                .filter(ExecutionTrace.id == uuid.UUID(data["trace_id"]))
                .one()
            )
            assert record.project_id == project.id
            assert record.function_name == "rls_probe_func"
        finally:
            real_commit_test_db.query(ExecutionTrace).filter(
                ExecutionTrace.project_id == project.id
            ).delete(synchronize_session=False)
            real_commit_test_db.query(models.ProjectMembership).filter(
                models.ProjectMembership.project_id == project.id
            ).delete(synchronize_session=False)
            real_commit_test_db.query(models.Project).filter(
                models.Project.id == project.id
            ).delete(synchronize_session=False)
            real_commit_test_db.commit()


@pytest.mark.integration
class TestConnectorIntegration:
    """Integration tests for connector functionality"""

    def test_full_trigger_flow(self, authenticated_client: TestClient):
        """Test complete flow: check status, trigger test, check status again"""
        from rhesis.backend.app.services.connector.schemas import ConnectionStatus

        project_id = _TEST_PROJECT_ID
        environment = "development"

        with (
            patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr,
            patch(_MEMBERSHIP_GUARD),
        ):
            # Initially not connected
            mock_mgr.has_local_route = Mock(return_value=False)
            mock_mgr.get_connection_status = Mock(
                return_value=ConnectionStatus(
                    project_id=project_id,
                    environment=environment,
                    connected=False,
                    functions=[],
                )
            )

            # Check initial status
            response = authenticated_client.get(
                f"/connector/status/{project_id}", params={"environment": environment}
            )
            assert response.status_code == status.HTTP_200_OK
            assert response.json()["connected"] is False

            # Try to trigger test (should fail - project found but not connected)
            response = authenticated_client.post(
                "/connector/trigger",
                json={
                    "project_id": project_id,
                    "environment": environment,
                    "function_name": "test_func",
                    "inputs": {},
                },
            )
            assert response.status_code == status.HTTP_404_NOT_FOUND

            # Simulate connection
            mock_mgr.has_local_route = Mock(return_value=True)
            mock_mgr.get_connection_status = Mock(
                return_value=ConnectionStatus(
                    project_id=project_id,
                    environment=environment,
                    connected=True,
                    functions=[],
                )
            )
            mock_mgr.send_test_request = AsyncMock(return_value=True)

            # Check status again
            response = authenticated_client.get(
                f"/connector/status/{project_id}", params={"environment": environment}
            )
            assert response.status_code == status.HTTP_200_OK
            assert response.json()["connected"] is True

            # Trigger test (should succeed now)
            response = authenticated_client.post(
                "/connector/trigger",
                json={
                    "project_id": project_id,
                    "environment": environment,
                    "function_name": "test_func",
                    "inputs": {"test": "data"},
                },
            )
            assert response.status_code == status.HTTP_200_OK
            assert response.json()["success"] is True


@pytest.mark.unit
class TestConnectorEdgeCases:
    """Test edge cases and error scenarios"""

    def test_trigger_with_missing_fields(self, authenticated_client: TestClient):
        """Test trigger request with missing required fields"""
        response = authenticated_client.post(
            "/connector/trigger",
            json={
                "project_id": _TEST_PROJECT_ID,
                # Missing environment, function_name, inputs
            },
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_trace_with_invalid_data(self, authenticated_client: TestClient):
        """Test legacy connector trace endpoint with invalid data"""
        response = authenticated_client.post(
            "/connector/trace",
            json={
                "invalid": "data",
                # Missing required fields
            },
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_get_status_nonexistent_project(self, authenticated_client: TestClient):
        """Test getting status for nonexistent project"""
        from rhesis.backend.app.services.connector.schemas import ConnectionStatus

        mock_status = ConnectionStatus(
            project_id=_STATUS_PROJECT_ID,
            environment="development",
            connected=False,
            functions=[],
        )

        with (
            patch("rhesis.backend.app.routers.connector.connection_manager") as mock_mgr,
            patch(_MEMBERSHIP_GUARD),
        ):
            mock_mgr.get_connection_status = Mock(return_value=mock_status)

            response = authenticated_client.get(f"/connector/status/{_STATUS_PROJECT_ID}")

            assert response.status_code == status.HTTP_200_OK
            data = response.json()
            assert data["connected"] is False


async def test_message_loop_opens_no_session_for_test_result():
    """The message loop must not open a session per inbound frame.

    A session is a pool checkout plus a GUC round trip on the event loop, and
    the SDK sends one of these frames per finished test. Only the handlers that
    actually query should pay for one.
    """
    from rhesis.backend.app.routers import connector as connector_router
    from rhesis.backend.app.services.connector.schemas import WebSocketConnectionContext

    frames = [
        json.dumps(
            {
                "type": "test_result",
                "test_run_id": "invoke_abc123",
                "status": "success",
                "output": {},
                "duration_ms": 1.0,
            }
        )
    ]

    class _StubWebSocket:
        def __init__(self):
            self.sent = []

        async def receive_text(self):
            if frames:
                return frames.pop(0)
            raise WebSocketDisconnect()

        async def send_json(self, payload):
            self.sent.append(payload)

        async def close(self, **kwargs):
            pass

    context = WebSocketConnectionContext(
        user_id=str(uuid.uuid4()),
        organization_id=str(uuid.uuid4()),
        token_project_id=None,
    )

    def _explode(*args, **kwargs):
        raise AssertionError("the message loop must not open a database session")

    handled = AsyncMock(return_value=None)
    with (
        patch.object(connector_router, "get_db_with_tenant_variables", _explode),
        patch.object(connector_router.connection_manager, "handle_message", handled),
    ):
        with pytest.raises(WebSocketDisconnect):
            await connector_router._message_loop(_StubWebSocket(), context)

    handled.assert_awaited_once()
    assert "db" not in handled.await_args.kwargs
    assert callable(handled.await_args.kwargs["db_factory"])
