"""Tests for ConnectorManager."""

import asyncio
import inspect
import logging
import threading
from unittest.mock import AsyncMock, Mock, patch

import pytest

from rhesis.sdk.connector.manager import ConnectorManager
from rhesis.sdk.connector.types import ConnectionState, MessageType
from rhesis.sdk.telemetry import Tracer


def _make_create_task_mock():
    """Return a ``(mock_create_task, mock_task)`` pair.

    The mock ``create_task`` closes any coroutine it receives so that
    Python does not emit *RuntimeWarning: coroutine ... was never awaited*.
    """
    mock_task = Mock(spec=["cancel", "add_done_callback"])

    def _side_effect(coro, **kwargs):
        if inspect.iscoroutine(coro):
            coro.close()
        return mock_task

    mock_create_task = Mock(side_effect=_side_effect)
    return mock_create_task, mock_task


@pytest.fixture
def manager():
    """Create a connector manager for testing."""
    return ConnectorManager(
        api_key="test-api-key",
        project_id="test-project",
        environment="development",
        base_url="http://localhost:8080",
    )


@pytest.fixture
def sample_function():
    """Sample function for registration."""

    def sample_func(x: int, y: int = 10) -> int:
        return x + y

    return sample_func


def test_manager_initialization(manager):
    """Test manager initializes with correct configuration."""
    assert manager.api_key == "test-api-key"
    assert manager.project_id == "test-project"
    assert manager.environment == "development"
    assert manager.base_url == "http://localhost:8080"
    assert not manager._initialized
    assert manager._connection is None


def test_manager_has_components(manager):
    """Test manager has all required components."""
    assert hasattr(manager, "_registry")
    assert hasattr(manager, "_executor")
    assert hasattr(manager, "_tracer")


def test_manager_uses_telemetry_tracer(manager):
    """Test manager uses Tracer from telemetry module."""
    assert isinstance(manager._tracer, Tracer)


def test_build_endpoint_context_uses_handshake_identity_by_default(manager):
    """Without an override, context comes from the server's connect message."""
    manager._organization_id = "remote-org"
    manager._user_id = "remote-user"

    ctx = manager._build_endpoint_context()

    assert ctx.organization_id == "remote-org"
    assert ctx.user_id == "remote-user"


def test_build_endpoint_context_none_without_handshake_identity(manager):
    """No handshake identity and no override means no context."""
    assert manager._build_endpoint_context() is None


def test_build_endpoint_context_prefers_identity_override():
    """An identity_override wins even when the server sent its own identity."""
    from rhesis.sdk.context import EndpointContext

    override = EndpointContext(organization_id="local-org", user_id="local-user")
    manager = ConnectorManager(
        api_key="test-api-key",
        project_id="test-project",
        environment="development",
        base_url="http://localhost:8080",
        identity_override=override,
    )
    manager._organization_id = "remote-org"
    manager._user_id = "remote-user"

    assert manager._build_endpoint_context() is override


def test_identity_override_rejects_wrong_type():
    """A non-EndpointContext identity_override fails fast at construction."""
    with pytest.raises(TypeError, match="EndpointContext"):
        ConnectorManager(
            api_key="test-api-key",
            project_id="test-project",
            environment="development",
            base_url="http://localhost:8080",
            identity_override={"organization_id": "local-org", "user_id": "local-user"},
        )


@patch("rhesis.sdk.connector.manager.WebSocketConnection")
@patch("asyncio.get_running_loop")
def test_initialize(mock_get_loop, mock_ws_class, manager):
    """Test manager initialization."""
    # Mock get_running_loop to return a mock loop (instead of raising RuntimeError)
    mock_get_loop.return_value = Mock()

    mock_ws_instance = Mock()
    # Make connect() return an AsyncMock to avoid coroutine warnings
    mock_ws_instance.connect = AsyncMock()
    mock_ws_class.return_value = mock_ws_instance

    mock_create_task, _mock_task = _make_create_task_mock()

    with patch("asyncio.create_task", mock_create_task):
        manager.initialize()

    assert manager._initialized
    assert manager._connection is not None
    mock_ws_class.assert_called_once()
    mock_create_task.assert_called_once()


GRACE = 0.05
_WARNING_LOGGER = "rhesis.sdk.connector.manager"


@pytest.fixture
def short_grace(monkeypatch):
    monkeypatch.setattr(ConnectorManager, "NOT_CONNECTED_GRACE_SECONDS", GRACE)


@pytest.fixture
def mock_ws():
    """Patch WebSocketConnection with a disconnected mock socket."""
    with patch("rhesis.sdk.connector.manager.WebSocketConnection") as mock_ws_class:
        mock_ws_instance = Mock()
        mock_ws_instance.connect = AsyncMock()
        mock_ws_instance.websocket = None
        mock_ws_instance.state = ConnectionState.DISCONNECTED
        mock_ws_class.return_value = mock_ws_instance
        yield mock_ws_instance


def _not_connected_warnings(caplog):
    return [
        r
        for r in caplog.records
        if r.levelno == logging.WARNING and "not connected" in r.getMessage()
    ]


def test_register_without_loop_warns_after_grace_period(
    short_grace, mock_ws, manager, sample_function, caplog
):
    """Registering with no loop and never connecting warns, but only once the grace period ends.

    This is the web-server case: uvicorn imports the app module from ``uvicorn.main.run``, before
    ``asyncio.run``, so ``@endpoint`` registers with no loop. Nothing re-checks afterwards, so a
    quiet log here is indistinguishable from a working connector.
    """
    with caplog.at_level(logging.WARNING, logger=_WARNING_LOGGER):
        manager.register_function("sample_func", sample_function, {})
        timer = manager._warning_timer
        assert timer is not None
        assert _not_connected_warnings(caplog) == [], "must not warn before the grace period"

        timer.join(timeout=2)

    mock_ws.connect.assert_not_called()
    warnings = _not_connected_warnings(caplog)
    assert len(warnings) == 1, "the deferred connection must warn exactly once"
    message = warnings[0].getMessage()
    assert "start_connector()" in message
    assert "connect()" in message


def test_register_then_connect_does_not_warn(
    short_grace, mock_ws, manager, sample_function, caplog
):
    """The sync-script pattern: decorate first, call connect() last. No warning."""
    with caplog.at_level(logging.WARNING, logger=_WARNING_LOGGER):
        manager.register_function("sample_func", sample_function, {})
        timer = manager._warning_timer
        assert timer is not None

        async def _connect():
            # What client.connect() and client.start_connector() both call.
            manager._ensure_connection()
            await asyncio.gather(*manager._background_tasks)

        asyncio.run(_connect())

        assert manager._warning_timer is None
        timer.join(timeout=2)

    mock_ws.connect.assert_awaited_once()
    assert _not_connected_warnings(caplog) == []


def test_not_connected_timer_is_daemon(mock_ws, manager, sample_function):
    """The timer must never keep a process alive that would otherwise exit."""
    manager.register_function("sample_func", sample_function, {})
    try:
        assert manager._warning_timer.daemon
    finally:
        manager._cancel_not_connected_warning()


def test_repeated_registrations_start_one_timer(mock_ws, manager, sample_function):
    """Many registrations, from many threads, start a single timer."""
    with patch(
        "rhesis.sdk.connector.manager.threading.Timer", wraps=threading.Timer
    ) as timer_class:
        manager.register_function("sample_func", sample_function, {})
        manager.register_metric("sample_metric", sample_function, {})
        threads = [threading.Thread(target=manager._start_not_connected_warning) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    try:
        assert timer_class.call_count == 1
    finally:
        manager._cancel_not_connected_warning()
        manager._cancel_not_connected_warning()  # cancelling twice is safe


def test_no_timer_when_loop_is_running(mock_ws, manager, sample_function):
    """Registering inside a running loop connects right away, so there is nothing to warn about."""

    async def _register():
        manager.register_function("sample_func", sample_function, {})
        await asyncio.gather(*manager._background_tasks)

    with patch("rhesis.sdk.connector.manager.threading.Timer") as timer_class:
        asyncio.run(_register())

    timer_class.assert_not_called()
    assert manager._warning_timer is None
    mock_ws.connect.assert_awaited_once()


@patch("asyncio.get_running_loop")
def test_initialize_idempotent(mock_get_loop, manager):
    """Test that calling initialize multiple times is safe."""
    # Mock get_running_loop to return a mock loop (instead of raising RuntimeError)
    mock_get_loop.return_value = Mock()

    mock_create_task, _mock_task = _make_create_task_mock()

    with (
        patch("asyncio.create_task", mock_create_task),
        patch("rhesis.sdk.connector.manager.WebSocketConnection") as mock_ws_class,
    ):
        mock_ws_instance = Mock()
        mock_ws_instance.connect = AsyncMock()
        mock_ws_class.return_value = mock_ws_instance

        manager.initialize()
        manager.initialize()

    # Should only initialize once
    assert mock_create_task.call_count == 1


def test_register_function(manager, sample_function):
    """Test function registration."""
    mock_create_task, _mock_task = _make_create_task_mock()

    with (
        patch("asyncio.create_task", mock_create_task),
        patch("rhesis.sdk.connector.manager.WebSocketConnection") as mock_ws_class,
    ):
        mock_ws_instance = Mock()
        mock_ws_instance.connect = AsyncMock()
        mock_ws_class.return_value = mock_ws_instance

        manager.register_function("sample_func", sample_function, {"desc": "test"})

        assert manager._initialized
        assert manager._registry.has("sample_func")
        assert manager._registry.get("sample_func") == sample_function


def test_websocket_url_construction(manager):
    """Test WebSocket URL construction."""
    url = manager._get_websocket_url()
    assert url == "ws://localhost:8080/connector/ws"


def test_websocket_url_https_to_wss():
    """Test WebSocket URL construction from HTTPS to WSS."""
    manager = ConnectorManager(
        api_key="key",
        project_id="project",
        environment="development",
        base_url="https://api.example.com",
    )

    url = manager._get_websocket_url()
    assert url == "wss://api.example.com/connector/ws"


def test_websocket_url_strips_trailing_slash():
    """Test WebSocket URL construction strips trailing slash."""
    manager = ConnectorManager(
        api_key="key",
        project_id="project",
        environment="development",
        base_url="http://localhost:8080/",
    )

    url = manager._get_websocket_url()
    assert url == "ws://localhost:8080/connector/ws"


@pytest.mark.asyncio
async def test_handle_ping_message(manager):
    """Test handling ping message."""
    manager._connection = AsyncMock()

    await manager._handle_ping()

    manager._connection.send.assert_called_once_with({"type": MessageType.PONG})


@pytest.mark.asyncio
async def test_handle_unknown_message_type(manager):
    """Test handling unknown message type."""
    message = {"type": "unknown_type"}

    # Should not raise exception
    await manager._handle_message(message)


@pytest.mark.asyncio
async def test_handle_test_request_function_not_found(manager):
    """Test handling test request for non-existent function."""
    manager._connection = AsyncMock()

    message = {
        "type": MessageType.EXECUTE_TEST,
        "test_run_id": "test-123",
        "function_name": "nonexistent",
        "inputs": {},
    }

    await manager._handle_test_request(message)

    # Should send error result
    manager._connection.send.assert_called_once()
    call_args = manager._connection.send.call_args[0][0]
    assert call_args["status"] == "error"
    assert "not found" in call_args["error"]


@pytest.mark.asyncio
async def test_handle_test_request_success(manager, sample_function):
    """Test successful test execution."""
    manager._registry.register("sample_func", sample_function, {})
    manager._connection = AsyncMock()

    message = {
        "type": MessageType.EXECUTE_TEST,
        "test_run_id": "test-123",
        "function_name": "sample_func",
        "inputs": {"x": 5, "y": 10},
    }

    await manager._handle_test_request(message)

    manager._connection.send.assert_called_once()
    call_args = manager._connection.send.call_args[0][0]
    assert call_args["status"] == "success"
    assert call_args["output"] == 15
    assert call_args["test_run_id"] == "test-123"


@pytest.mark.asyncio
async def test_handle_test_request_execution_error(manager):
    """Test handling test execution errors."""

    def failing_func():
        raise ValueError("Test error")

    manager._registry.register("failing_func", failing_func, {})
    manager._connection = AsyncMock()

    message = {
        "type": MessageType.EXECUTE_TEST,
        "test_run_id": "test-123",
        "function_name": "failing_func",
        "inputs": {},
    }

    await manager._handle_test_request(message)

    call_args = manager._connection.send.call_args[0][0]
    assert call_args["status"] == "error"
    assert "Test error" in call_args["error"]


@pytest.mark.asyncio
async def test_send_registration(manager, sample_function):
    """Test sending function registration."""
    manager._registry.register("sample_func", sample_function, {"desc": "test"})
    manager._connection = AsyncMock()

    await manager._send_registration()

    manager._connection.send.assert_called_once()
    call_args = manager._connection.send.call_args[0][0]
    assert call_args["type"] == MessageType.REGISTER
    assert call_args["project_id"] == "test-project"
    assert call_args["environment"] == "development"
    assert len(call_args["functions"]) == 1
    assert call_args["functions"][0]["name"] == "sample_func"


@pytest.mark.asyncio
async def test_send_registration_no_connection(manager):
    """Test sending registration when no connection exists."""
    # Should not raise exception
    await manager._send_registration()


@pytest.mark.asyncio
async def test_shutdown(manager):
    """Test manager shutdown."""
    manager._connection = AsyncMock()
    manager._initialized = True

    await manager.shutdown()

    manager._connection.disconnect.assert_called_once()
    assert not manager._initialized


def test_trace_execution_delegates_to_tracer(manager, sample_function):
    """Test that trace_execution delegates to tracer."""
    with patch.object(manager._tracer, "trace_execution") as mock_trace:
        mock_trace.return_value = 42

        result = manager.trace_execution("func", sample_function, (1,), {"y": 2})

        assert result == 42
        mock_trace.assert_called_once_with("func", sample_function, (1,), {"y": 2}, None, None)


def test_trace_execution_with_span_name(manager, sample_function):
    """Test that trace_execution passes span_name to tracer."""
    with patch.object(manager._tracer, "trace_execution") as mock_trace:
        mock_trace.return_value = 42

        result = manager.trace_execution(
            "func", sample_function, (1,), {"y": 2}, span_name="ai.llm.invoke"
        )

        assert result == 42
        mock_trace.assert_called_once_with(
            "func", sample_function, (1,), {"y": 2}, "ai.llm.invoke", None
        )


@pytest.mark.asyncio
async def test_handle_acknowledged_messages(manager):
    """Test handling acknowledgment messages."""
    # These should not raise exceptions
    await manager._handle_message({"type": "connected", "status": "success"})
    await manager._handle_message({"type": "registered", "status": "success"})


@pytest.mark.asyncio
async def test_registration_errors_are_logged_as_warnings(manager, caplog):
    errors = [{"function": "chat", "error": "Quota exceeded for endpoints: 3/3 used"}]
    with caplog.at_level("WARNING", logger="rhesis.sdk.connector.manager"):
        await manager._handle_message({"type": "registered", "status": "error", "errors": errors})
    assert "Quota exceeded for endpoints" in caplog.text


@pytest.mark.asyncio
async def test_send_test_result(manager):
    """Test sending test result."""
    manager._connection = AsyncMock()

    await manager._send_test_result(
        test_run_id="test-123",
        status="success",
        output="result",
        error=None,
        duration_ms=100.5,
    )

    manager._connection.send.assert_called_once()
    call_args = manager._connection.send.call_args[0][0]
    assert call_args["test_run_id"] == "test-123"
    assert call_args["status"] == "success"
    assert call_args["output"] == "result"
    assert call_args["duration_ms"] == 100.5


@pytest.mark.asyncio
async def test_send_test_result_no_connection(manager):
    """Test sending test result when no connection."""
    # Should not raise exception
    await manager._send_test_result("test-123", "success", "result")


# ============================================================================
# Parameter injection tests
# ============================================================================


def _param_schema(*fields):
    """Build a valid ParameterSchema dict for tests."""
    return {"fields": [{"name": n, "type": t} for n, t in fields]}


@pytest.mark.asyncio
async def test_handle_test_request_sets_parameters_context(manager):
    """_handle_test_request sets _parameters_context from execute message."""
    import uuid

    from rhesis.sdk.decorators._state import _parameters_context

    captured_ctx = None

    def capturing_func(x: int = 1) -> int:
        nonlocal captured_ctx
        captured_ctx = _parameters_context.get(None)
        return x

    manager._registry.register("cap_func", capturing_func, {})
    manager._connection = AsyncMock()

    exp_id = str(uuid.uuid4())
    message = {
        "type": MessageType.EXECUTE_TEST,
        "test_run_id": "run-1",
        "function_name": "cap_func",
        "inputs": {"x": 42},
        "parameter_experiment_id": exp_id,
        "parameter_version": "v_abc",
        "parameter_source": "environment",
        "parameter_source_environment": "default",
        "parameters": {"model": "gpt-4o", "temperature": 0.9},
        "parameter_schema": _param_schema(("model", "string"), ("temperature", "number")),
    }

    await manager._handle_test_request(message)

    assert captured_ctx is not None
    assert captured_ctx.version == "v_abc"
    assert captured_ctx.source == "environment"
    assert captured_ctx.source_environment == "default"

    call_args = manager._connection.send.call_args[0][0]
    assert call_args["status"] == "success"
    assert call_args["output"] == 42


@pytest.mark.asyncio
async def test_handle_test_request_context_reset_after_execution(manager):
    """_parameters_context is reset after function execution completes."""
    import uuid

    from rhesis.sdk.decorators._state import _parameters_context

    def simple_func(x: int = 1) -> int:
        return x

    manager._registry.register("simple", simple_func, {})
    manager._connection = AsyncMock()

    message = {
        "type": MessageType.EXECUTE_TEST,
        "test_run_id": "run-2",
        "function_name": "simple",
        "inputs": {"x": 1},
        "parameter_experiment_id": str(uuid.uuid4()),
        "parameter_version": "v_1",
        "parameter_source": "version",
        "parameters": {"model": "gpt-4"},
        "parameter_schema": _param_schema(("model", "string")),
    }

    await manager._handle_test_request(message)

    assert _parameters_context.get(None) is None


@pytest.mark.asyncio
async def test_handle_test_request_legacy_parameters_kwarg_warns(manager):
    """Using parameters=True in metadata triggers DeprecationWarning."""
    import uuid
    import warnings

    def param_func(x: int = 1, model: str = "default") -> dict:
        return {"x": x, "model": model}

    manager._registry.register("param_func", param_func, {"parameters": True})
    manager._connection = AsyncMock()

    message = {
        "type": MessageType.EXECUTE_TEST,
        "test_run_id": "run-3",
        "function_name": "param_func",
        "inputs": {"x": 10},
        "parameter_experiment_id": str(uuid.uuid4()),
        "parameter_version": "v_1",
        "parameter_source": "environment",
        "parameter_source_environment": "default",
        "parameters": {"model": "gpt-4o"},
        "parameter_schema": _param_schema(("model", "string")),
    }

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        await manager._handle_test_request(message)

    deprecation_warnings = [x for x in w if issubclass(x.category, DeprecationWarning)]
    assert len(deprecation_warnings) >= 1
    assert "deprecated" in str(deprecation_warnings[0].message).lower()

    call_args = manager._connection.send.call_args[0][0]
    assert call_args["status"] == "success"
    assert call_args["output"]["model"] == "gpt-4o"


@pytest.mark.asyncio
async def test_handle_test_request_no_params_no_warning(manager, sample_function):
    """No DeprecationWarning when no parameters metadata is set."""
    import warnings

    manager._registry.register("sample_func", sample_function, {})
    manager._connection = AsyncMock()

    message = {
        "type": MessageType.EXECUTE_TEST,
        "test_run_id": "run-4",
        "function_name": "sample_func",
        "inputs": {"x": 5, "y": 10},
    }

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        await manager._handle_test_request(message)

    deprecation_warnings = [x for x in w if issubclass(x.category, DeprecationWarning)]
    assert len(deprecation_warnings) == 0

    call_args = manager._connection.send.call_args[0][0]
    assert call_args["status"] == "success"
    assert call_args["output"] == 15


def _keyed_manager(project_id=None):
    return ConnectorManager(
        api_key="test-api-key",
        project_id=project_id,
        environment="staging",
        base_url="http://localhost:8080",
    )


async def _registration(manager):
    manager._connection = AsyncMock()
    manager._metric_registry.register("score", lambda output: 1.0, {})
    await manager._send_registration()
    return manager._connection.send.call_args[0][0]


@pytest.mark.asyncio
async def test_metric_only_connector_takes_the_project_from_connected():
    """With only an API key, the project named on connect is the one registered."""
    manager = _keyed_manager()

    await manager._handle_message(
        {"type": "connected", "connection_id": "c", "project_id": "key-project"}
    )
    sent = await _registration(manager)

    assert manager.project_id == "key-project"
    assert sent["project_id"] == "key-project"
    assert sent["environment"] == "staging"
    assert [m["name"] for m in sent["metrics"]] == ["score"]


@pytest.mark.asyncio
async def test_registration_before_connected_still_names_the_environment():
    sent = await _registration(_keyed_manager())

    assert sent["project_id"] is None
    assert sent["environment"] == "staging"


@pytest.mark.asyncio
async def test_given_project_is_sent_even_when_the_key_names_another():
    """The backend refuses a mismatch, so the SDK must not paper over it."""
    manager = _keyed_manager("configured-project")

    await manager._handle_message({"type": "connected", "project_id": "key-project"})
    sent = await _registration(manager)

    assert sent["project_id"] == "configured-project"


def test_no_project_headers_on_the_socket():
    manager = _keyed_manager("configured-project")
    with patch("rhesis.sdk.connector.manager.WebSocketConnection") as ws_cls:
        manager.initialize()

    headers = ws_cls.call_args.kwargs["headers"]
    assert "X-Rhesis-Project" not in headers
    assert "X-Rhesis-Environment" not in headers
