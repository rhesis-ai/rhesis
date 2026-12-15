"""Connector manager for bidirectional communication."""

import asyncio
import logging
import threading
import uuid
from collections.abc import Callable, Coroutine
from typing import Any

from rhesis.environments import is_valid_environment
from rhesis.sdk.code_state import empty_state, read_code_state
from rhesis.sdk.config import backend_headers
from rhesis.sdk.connector.connection import WebSocketConnection
from rhesis.sdk.connector.executor import TestExecutor
from rhesis.sdk.connector.outbox import ResultOutbox
from rhesis.sdk.connector.registry import (
    DEFAULT_METRIC_PARAMS,
    FunctionRegistry,
    MetricRegistry,
    ProbeRegistry,
)
from rhesis.sdk.connector.schemas import (
    REGISTERED_ENDPOINT_IDS,
    ExecuteMetricMessage,
    ExecuteProbeMessage,
    ExecuteTestMessage,
    MetricResultMessage,
    ProbeResultMessage,
    RegisterMessage,
    TestResultMessage,
    TestStatus,
)
from rhesis.sdk.connector.types import ConnectionState, Environment, MessageType, RetryConfig
from rhesis.sdk.probes import ProbeContext, ProbePhase
from rhesis.sdk.telemetry import Tracer

logger = logging.getLogger(__name__)


async def _code_state() -> dict[str, Any]:
    """The process's git state, read off the event loop. Never raises."""
    try:
        return await asyncio.to_thread(read_code_state)
    except Exception as e:
        return empty_state(f"could not read the code state: {e}")


class ConnectorManager:
    """Manages WebSocket connection and function registry for remote endpoint testing."""

    # Sync scripts decorate first and call connect() last, so give them time before warning.
    NOT_CONNECTED_GRACE_SECONDS = 10.0
    # How often a registered connection checks for results due for a resend.
    RESEND_CHECK_SECONDS = 10.0

    def __init__(
        self,
        api_key: str,
        project_id: str | None = None,
        environment: str = "development",
        base_url: str = "ws://localhost:8080",
        identity_override: Any | None = None,
    ):
        """
        Initialize connector manager.

        Args:
            api_key: API key for authentication
            project_id: Project identifier, if known. The backend binds the
                connector to the API key's project and refuses a different one;
                when unset, it is taken from the backend's ``connected`` message.
            environment: Environment name (default: "development")
            base_url: Base URL for WebSocket connection
            identity_override: Optional ``EndpointContext`` to use in place of
                the organization/user identity the server sends on connect.
                For running this process's own endpoints against a remote
                Rhesis instance, where the remote identity would otherwise
                be applied to this process's local data.

        Raises:
            ValueError: If environment is not valid
            TypeError: If identity_override is set but isn't an EndpointContext
        """
        environment = environment.lower()

        if not is_valid_environment(environment):
            raise ValueError(
                f"Invalid environment: '{environment}'. "
                f"Valid environments: {', '.join(Environment.ALL)}, or local-<checkout id> "
                "as `rhesis connect` writes it"
            )

        if identity_override is not None:
            from rhesis.sdk.context import EndpointContext

            if not isinstance(identity_override, EndpointContext):
                raise TypeError(
                    "identity_override must be an EndpointContext, got "
                    f"{type(identity_override).__name__}"
                )

        self.api_key = api_key
        self.project_id = project_id
        self.environment = environment
        self.base_url = base_url
        self._identity_override = identity_override

        self._registry = FunctionRegistry()
        self._metric_registry = MetricRegistry()
        self._probe_registry = ProbeRegistry()
        self._executor = TestExecutor()
        self._tracer = Tracer(
            api_key=api_key,
            project_id=project_id,
            environment=environment,
            base_url=base_url,
        )

        self._connection: WebSocketConnection | None = None
        self._connection_id: str | None = None
        self._organization_id: str | None = None
        self._user_id: str | None = None
        self._initialized = False
        # The event loop only holds a weak reference to a running task, so a task
        # nothing else refers to can be collected mid-flight. Hold them here.
        self._background_tasks: set[asyncio.Task] = set()
        # Registration can happen at import time on any thread, so guard the timer.
        self._warning_lock = threading.Lock()
        self._warning_timer: threading.Timer | None = None
        self._connect_started = False
        self._outbox = ResultOutbox(self._send_to_backend)
        # The socket the backend last acknowledged a registration on.
        self._registered_socket: Any = None
        self._resend_task: asyncio.Task | None = None
        # Platform endpoint id of each registered function, from the backend's reply.
        self._endpoint_ids: dict[str, str] = {}

    def _spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task:
        """Start a background task, keeping a reference until it finishes."""
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    def initialize(self) -> None:
        """Initialize WebSocket connection."""
        if self._initialized:
            logger.warning("Connector already initialized")
            return

        ws_url = self._get_websocket_url()

        self._connection = WebSocketConnection(
            url=ws_url,
            headers=backend_headers(self.api_key),
            on_message=self._handle_message,
            on_connect=self._handle_connect,
        )

        if not self._start_connection():
            self._start_not_connected_warning()

        self._initialized = True
        msg = "Connector initialized"
        if self.project_id:
            msg += f" for project {self.project_id}"
        logger.info(msg)

    def _start_connection(self) -> bool:
        """Dial the socket if a loop is running. Returns False when there is none."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False
        self._spawn(self._connection.connect())
        self._cancel_not_connected_warning()
        return True

    def _start_not_connected_warning(self) -> None:
        """Warn after a grace period if nothing has started the connection by then."""
        with self._warning_lock:
            if self._connect_started or self._warning_timer is not None:
                return
            timer = threading.Timer(self.NOT_CONNECTED_GRACE_SECONDS, self._warn_not_connected)
            # Daemon, so a script that exits without connecting is not held open by the timer.
            timer.daemon = True
            timer.name = "rhesis-connector-warning"
            self._warning_timer = timer
            timer.start()

    def _cancel_not_connected_warning(self, *, connect_started: bool = True) -> None:
        with self._warning_lock:
            self._connect_started = connect_started
            if self._warning_timer is not None:
                self._warning_timer.cancel()
                self._warning_timer = None

    def _warn_not_connected(self) -> None:
        with self._warning_lock:
            # A connect can land between the timer firing and taking the lock.
            if self._connect_started:
                return
            self._warning_timer = None
        # Nothing re-checks this later, so the connector stays offline until someone starts
        # it from inside a loop. A web server registers endpoints at import time, which uvicorn
        # does before asyncio.run(), and a silent miss looks exactly like success.
        logger.warning(
            "Connector registered with no running event loop, so it is not connected. "
            "Web apps: call client.start_connector() from a startup hook "
            "(FastAPI lifespan). Sync scripts: call client.connect()."
        )

    @property
    def connection_id(self) -> str | None:
        """The server-assigned connection ID, available after connect."""
        return self._connection_id

    def _build_endpoint_context(self):
        """Build the ``EndpointContext`` for an incoming execute-test request.

        Returns ``identity_override`` when one was configured. Otherwise
        builds one from the connection's identity, or ``None`` if the
        server has not yet sent identity fields (e.g. connecting to an
        older backend).
        """
        if self._identity_override is not None:
            return self._identity_override

        if not self._organization_id or not self._user_id:
            return None
        from rhesis.sdk.context import EndpointContext

        return EndpointContext(
            organization_id=self._organization_id,
            user_id=self._user_id,
            project_id=self.project_id or "",
        )

    def _ensure_connection(self) -> None:
        """Ensure WebSocket connection is started (if not already)."""
        if not self._initialized:
            return

        # Check if connection exists but isn't started
        if self._connection and self._connection.state == ConnectionState.DISCONNECTED:
            # No event loop means the connection starts later, from connect() or start_connector().
            self._start_connection()

    def register_function(self, name: str, func: Callable, metadata: dict[str, Any]) -> None:
        """
        Register a function for remote triggering.

        Args:
            name: Function name
            func: Function callable
            metadata: Additional metadata
        """
        if not self._initialized:
            self.initialize()

        self._registry.register(name, func, metadata)

        # If connection is active, send updated registration
        if self._connection and self._connection.websocket:
            try:
                self._spawn(self._send_registration())
            except RuntimeError:
                # No event loop running, registration will be sent when connection is established
                logger.debug("No event loop running, registration will be sent on connection")

    def register_metric(self, name: str, func: Callable, metadata: dict[str, Any]) -> None:
        """
        Register an SDK-side metric for remote evaluation.

        Args:
            name: Metric name
            func: Metric callable
            metadata: Additional metadata (score_type, accepted_params, etc.)
        """
        if not self._initialized:
            self.initialize()

        self._metric_registry.register(name, func, metadata)

        # If connection is active, send updated registration
        if self._connection and self._connection.websocket:
            try:
                self._spawn(self._send_registration())
            except RuntimeError:
                logger.debug("No event loop running, registration will be sent on connection")

    def register_probe(self, name: str, func: Callable, metadata: dict[str, Any]) -> None:
        """Register a probe the backend calls before and after each test."""
        if not self._initialized:
            self.initialize()

        self._probe_registry.register(name, func, metadata)

        if self._connection and self._connection.websocket:
            try:
                self._spawn(self._send_registration())
            except RuntimeError:
                logger.debug("No event loop running, registration will be sent on connection")

    async def _handle_connect(self) -> None:
        """Handle successful connection/reconnection - send registration."""
        try:
            # Brief delay to ensure connection is stable
            await asyncio.sleep(RetryConfig.REGISTRATION_DELAY)
            await self._send_registration()
        except Exception as e:
            logger.error(f"Error handling connection: {e}")

    async def _send_registration(self) -> None:
        """Send function and metric registration to backend."""
        if not self._connection:
            return

        functions = self._registry.get_all_metadata()
        metrics = self._metric_registry.get_all_metadata()

        message = RegisterMessage(
            project_id=self.project_id or None,
            environment=self.environment,
            functions=functions,
            metrics=metrics,
            probes=self._probe_registry.get_all_metadata(),
            code=await _code_state(),
        )

        try:
            await self._connection.send(message.model_dump())
            logger.info(
                f"Sent registration for {len(functions)} function(s) and {len(metrics)} metric(s)"
            )
        except Exception as e:
            logger.error(f"Error sending registration: {e}")

    async def _handle_message(self, message: dict[str, Any]) -> None:
        """
        Handle incoming messages from backend.

        Args:
            message: Message dictionary
        """
        message_type = message.get("type")

        if message_type == MessageType.EXECUTE_TEST.value:
            self._spawn(self._handle_test_request(message))
        elif message_type == MessageType.EXECUTE_METRIC.value:
            self._spawn(self._handle_metric_request(message))
        elif message_type == MessageType.EXECUTE_PROBE.value:
            self._spawn(self._handle_probe_request(message))
        elif message_type == MessageType.PING.value:
            await self._handle_ping()
        elif message_type == MessageType.CONNECTED.value:
            cid = message.get("connection_id")
            if cid:
                self._connection_id = cid
            self._organization_id = message.get("organization_id")
            self._user_id = message.get("user_id")
            # Registration then names this project, which the backend checks it against.
            if not self.project_id and message.get("project_id"):
                self.project_id = message["project_id"]
            logger.debug(
                f"Connected (connection_id={self._connection_id}, "
                f"org={self._organization_id}, user={self._user_id})"
            )
        elif message_type == MessageType.RESULT_ACK.value:
            self._outbox.ack(
                message.get("test_run_id")
                or message.get("metric_run_id")
                or message.get("probe_run_id")
            )
        elif message_type == MessageType.REGISTERED.value:
            self._handle_registered(message)
            if message.get("status") == "error":
                # E.g. a function left unregistered because the org is at its endpoint limit.
                logger.warning(
                    f"Registration finished with errors: "
                    f"{message.get('errors') or message.get('error')}"
                )
            else:
                logger.debug(f"Received acknowledgment: {message_type}")
        else:
            logger.warning(f"Unknown message type: {message_type}")

    async def _handle_test_request(self, message: dict[str, Any]) -> None:
        """
        Handle test execution request.

        Args:
            message: Test execution message
        """
        from rhesis.sdk.models.parameters import (
            ParameterSchema,
            ResolvedParameters,
            validate_values_against_schema,
        )

        try:
            test_msg = ExecuteTestMessage(**message)
            function_name = test_msg.function_name
            test_run_id = test_msg.test_run_id
            inputs = test_msg.inputs

            logger.info(f"Executing test for function: {function_name}")

            resolved_params = None
            if test_msg.parameter_experiment_id and test_msg.parameter_schema:
                try:
                    schema = ParameterSchema.model_validate(test_msg.parameter_schema)
                    typed_values = validate_values_against_schema(test_msg.parameters, schema)
                    src = test_msg.parameter_source or "version"
                    if src == "label":
                        src = "environment"
                    resolved_params = ResolvedParameters(
                        values=typed_values,
                        experiment_id=uuid.UUID(str(test_msg.parameter_experiment_id)),
                        version=test_msg.parameter_version or "",
                        source=src,
                        source_environment=test_msg.parameter_source_environment,
                        schema=schema,
                    )
                except Exception as e:
                    logger.warning(f"Failed to parse resolved parameters: {e}")

            # Validate function exists
            if not self._registry.has(function_name):
                await self._send_test_result(
                    test_run_id,
                    status=TestStatus.ERROR,
                    error=f"Function '{function_name}' not found in registry",
                    duration_ms=0,
                )
                return

            # Get function and its metadata (including serializers)
            func = self._registry.get(function_name)
            metadata = self._registry.get_metadata(function_name) or {}
            serializers = metadata.get("serializers")

            # Execute function via executor with serializers
            if func is None:
                await self._send_test_result(
                    test_run_id,
                    status=TestStatus.ERROR,
                    error=f"Function '{function_name}' could not be loaded",
                    duration_ms=0,
                )
                return

            from rhesis.sdk.decorators._state import _parameters_context, _test_parameters_context

            token = _parameters_context.set(resolved_params)
            tp_token = _test_parameters_context.set(test_msg.test_parameters or {})
            try:
                # Legacy path: merge resolved parameter values into inputs
                # when the endpoint declares parameters=True or a list.
                # Deprecated: use {{ experiment_parameters.* }} in request_mapping.
                expects_params = metadata.get("parameters", False)
                if expects_params and resolved_params:
                    import warnings

                    warnings.warn(
                        f"@endpoint(parameters=...) on '{function_name}' is "
                        f"deprecated. Use '{{{{ experiment_parameters.<name> }}}}' "
                        f"in request_mapping instead.",
                        DeprecationWarning,
                        stacklevel=2,
                    )
                    native = resolved_params.as_native()
                    if isinstance(expects_params, list):
                        native = {k: v for k, v in native.items() if k in expects_params}
                    for k, v in native.items():
                        if k in inputs and inputs[k] != v:
                            logger.warning(
                                "Parameter %r overrides input (param=%r, input=%r)",
                                k,
                                v,
                                inputs[k],
                            )
                        inputs[k] = v

                endpoint_context = self._build_endpoint_context()
                result = await self._executor.execute(
                    func,
                    function_name,
                    inputs,
                    serializers=serializers,
                    endpoint_context=endpoint_context,
                )
            finally:
                _parameters_context.reset(token)
                _test_parameters_context.reset(tp_token)

            # Send result
            await self._send_test_result(
                test_run_id,
                status=result["status"],
                output=result["output"],
                error=result["error"],
                duration_ms=result["duration_ms"],
                trace_id=result.get("trace_id"),
            )

        except Exception as e:
            logger.error(f"Error handling test request: {e}")

    async def _send_test_result(
        self,
        test_run_id: str,
        status: TestStatus,
        output: Any = None,
        error: str | None = None,
        duration_ms: float = 0,
        trace_id: str | None = None,
    ) -> None:
        """
        Send test result back to backend.

        Args:
            test_run_id: Test run identifier
            status: "success" or "error"
            output: Function output (if successful)
            error: Error message (if failed)
            duration_ms: Execution duration in milliseconds
            trace_id: Optional trace ID for linking to traces
        """
        if not self._connection:
            return

        message = TestResultMessage(
            test_run_id=test_run_id,
            status=status,
            output=output,
            error=error,
            duration_ms=duration_ms,
            trace_id=trace_id,
            code=await _code_state(),
        )

        if await self._outbox.send(message.model_dump()):
            logger.info(f"Sent test result for run {test_run_id}: {status}")

    async def _handle_metric_request(self, message: dict[str, Any]) -> None:
        """
        Handle metric execution request from backend.

        Args:
            message: Execute metric message
        """
        try:
            metric_msg = ExecuteMetricMessage(**message)
            metric_name = metric_msg.metric_name
            metric_run_id = metric_msg.metric_run_id
            inputs = metric_msg.inputs

            logger.info(f"Executing metric: {metric_name}")

            if not self._metric_registry.has(metric_name):
                await self._send_metric_result(
                    metric_run_id,
                    status=TestStatus.ERROR,
                    error=f"Metric '{metric_name}' not found in registry",
                    duration_ms=0,
                )
                return

            metric_func = self._metric_registry.get(metric_name)

            if metric_func is None:
                await self._send_metric_result(
                    metric_run_id,
                    status=TestStatus.ERROR,
                    error=f"Metric '{metric_name}' could not be loaded",
                    duration_ms=0,
                )
                return

            metadata = self._metric_registry.get_metadata(metric_name) or {}
            accepted_params = metadata.get("accepted_params", list(DEFAULT_METRIC_PARAMS))

            result = await self._executor.execute_metric(
                metric_func, metric_name, inputs, accepted_params
            )

            await self._send_metric_result(
                metric_run_id,
                status=result["status"],
                score=result.get("score"),
                details=result.get("details", {}),
                error=result.get("error"),
                duration_ms=result["duration_ms"],
            )

        except Exception as e:
            logger.error(f"Error handling metric request: {e}")

    async def _send_metric_result(
        self,
        metric_run_id: str,
        status: TestStatus,
        score: Any = None,
        details: dict[str, Any] | None = None,
        error: str | None = None,
        duration_ms: float = 0,
    ) -> None:
        """
        Send metric result back to backend.

        Args:
            metric_run_id: Metric run identifier
            status: "success" or "error"
            score: Metric score (if successful)
            details: Additional details (if successful)
            error: Error message (if failed)
            duration_ms: Execution duration in milliseconds
        """
        if not self._connection:
            return

        message = MetricResultMessage(
            metric_run_id=metric_run_id,
            status=status,
            score=score,
            details=details or {},
            error=error,
            duration_ms=duration_ms,
        )

        if await self._outbox.send(message.model_dump()):
            logger.info(f"Sent metric result for run {metric_run_id}: {status}")

    async def _handle_probe_request(self, message: dict[str, Any]) -> None:
        """Read a probe's state for the backend, before or after a test."""
        try:
            probe_msg = ExecuteProbeMessage(**message)
        except Exception as e:
            logger.error(f"Invalid probe request: {e}")
            return
        func = self._probe_registry.get(probe_msg.probe_name)
        try:
            context = ProbeContext(
                test_run_id=str(probe_msg.context.get("test_run_id", "")),
                test_id=str(probe_msg.context.get("test_id", "")),
                repeat_index=int(probe_msg.context.get("repeat_index") or 0),
                phase=ProbePhase(probe_msg.phase),
            )
        except (TypeError, ValueError) as e:
            context, error = None, f"Invalid probe request: {e}"
        else:
            error = f"Probe '{probe_msg.probe_name}' is not registered in this process"
        if func is None or context is None:
            result = {"status": TestStatus.ERROR, "state": None, "error": error, "duration_ms": 0}
        else:
            metadata = self._probe_registry.get_metadata(probe_msg.probe_name)
            result = await self._executor.execute_probe(
                func, probe_msg.probe_name, context, metadata.get("takes_context", True)
            )
        reply = ProbeResultMessage(probe_run_id=probe_msg.probe_run_id, **result)
        if self._connection and await self._outbox.send(reply.model_dump()):
            logger.info(f"Sent probe result {probe_msg.probe_name} ({probe_msg.phase})")

    async def _send_to_backend(self, message: dict[str, Any]) -> None:
        if not self._connection:
            raise RuntimeError("WebSocket not connected")
        await self._connection.send(message)

    def _handle_registered(self, message: dict[str, Any]) -> None:
        """The backend routes this scope to us again: resend what it has not confirmed."""
        self._outbox.acks = message.get("result_ack") is True
        endpoint_ids = message.get(REGISTERED_ENDPOINT_IDS)
        if isinstance(endpoint_ids, dict):
            self._endpoint_ids = {
                name: endpoint_id
                for name, endpoint_id in endpoint_ids.items()
                if isinstance(endpoint_id, str)
            }
        socket = self._connection.websocket if self._connection else None
        # Re-registering on the same socket (a newly decorated function) changes nothing
        # about delivery; only a new socket needs everything sent again.
        new_socket = socket is not self._registered_socket
        self._registered_socket = socket
        if self._outbox:
            self._spawn(self._outbox.flush(resend_all=new_socket))
        if self._resend_task is None or self._resend_task.done():
            self._resend_task = self._spawn(self._resend_loop())

    def endpoint_id(self, function_name: str) -> str | None:
        """The platform endpoint a registered function belongs to, once the backend said."""
        return self._endpoint_ids.get(function_name)

    def _is_registered_now(self) -> bool:
        connection = self._connection
        return (
            connection is not None
            and connection.state == ConnectionState.CONNECTED
            and connection.websocket is not None
            and connection.websocket is self._registered_socket
        )

    async def _resend_loop(self) -> None:
        """Resend results that went unsent or unacknowledged, while registered."""
        while True:
            await asyncio.sleep(self.RESEND_CHECK_SECONDS)
            if self._outbox and self._is_registered_now():
                await self._outbox.flush()

    async def _handle_ping(self) -> None:
        """Handle ping message by sending pong."""
        if not self._connection:
            return

        # The backend pings quiet connections every few minutes; not worth an info line.
        logger.debug(
            f"Received ping from backend [project={self.project_id}, env={self.environment}]"
        )

        try:
            await self._connection.send({"type": MessageType.PONG.value})
            logger.debug(
                f"Pong sent successfully [project={self.project_id}, env={self.environment}]"
            )
        except Exception as e:
            logger.error(
                f"Error sending pong [project={self.project_id}, env={self.environment}]: {e}"
            )

    def _get_websocket_url(self) -> str:
        """
        Construct WebSocket URL.

        Returns:
            WebSocket URL
        """
        # Convert http(s) to ws(s)
        if self.base_url.startswith("http://"):
            ws_url = self.base_url.replace("http://", "ws://")
        elif self.base_url.startswith("https://"):
            ws_url = self.base_url.replace("https://", "wss://")
        else:
            ws_url = self.base_url

        # Ensure no trailing slash
        ws_url = ws_url.rstrip("/")

        return f"{ws_url}/connector/ws"

    async def shutdown(self) -> None:
        """Shutdown connector and close connection."""
        # Reset rather than mark started, so a later initialize() can warn again.
        self._cancel_not_connected_warning(connect_started=False)
        for task in list(self._background_tasks):
            task.cancel()
        self._background_tasks.clear()
        if self._connection:
            await self._connection.disconnect()
        self._initialized = False
        logger.info("Connector shutdown complete")

    def trace_execution(
        self,
        function_name: str,
        func: Callable,
        args: tuple,
        kwargs: dict,
        span_name: str | None = None,
        extra_attributes: dict | None = None,
    ) -> Any:
        """
        Trace function execution and send telemetry to backend.

        Delegates to the Tracer for actual tracing logic.

        Args:
            function_name: Name of the function being traced
            func: The function to execute
            args: Positional arguments
            kwargs: Keyword arguments
            span_name: Optional custom span name (e.g., 'ai.llm.invoke')
            extra_attributes: Optional additional span attributes

        Returns:
            Function result (or wrapped generator)
        """
        return self._tracer.trace_execution(
            function_name, func, args, kwargs, span_name, extra_attributes
        )

    async def trace_execution_async(
        self,
        function_name: str,
        func: Callable,
        args: tuple,
        kwargs: dict,
        span_name: str | None = None,
        extra_attributes: dict | None = None,
    ) -> Any:
        """
        Trace async function execution and send telemetry to backend.

        Delegates to the Tracer for actual tracing logic.

        Args:
            function_name: Name of the function being traced
            func: The async function to execute
            args: Positional arguments
            kwargs: Keyword arguments
            span_name: Optional custom span name (e.g., 'ai.llm.invoke')
            extra_attributes: Optional additional span attributes

        Returns:
            Function result
        """
        return await self._tracer.trace_execution_async(
            function_name, func, args, kwargs, span_name, extra_attributes
        )
