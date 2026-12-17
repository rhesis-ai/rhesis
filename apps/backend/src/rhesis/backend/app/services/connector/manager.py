"""Connection manager for WebSocket connections with SDKs."""

import asyncio
import json
import logging
import random
from collections import OrderedDict
from typing import Any, Dict, List, Optional

from fastapi import WebSocket
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from rhesis.backend.app.models.enums import EndpointEnvironment
from rhesis.backend.app.services.connector.calls import CallTrackingMixin
from rhesis.backend.app.services.connector.handler import message_handler
from rhesis.backend.app.services.connector.pending import (
    EXECUTE_METRIC,
    EXECUTE_PROBE,
    METRIC,
    PROBE,
    TEST,
    PendingCall,
    compare_and_delete,
    refresh_if_ours,
)
from rhesis.backend.app.services.connector.redis_client import redis_manager
from rhesis.backend.app.services.connector.routes import (
    REDIS_ROUTE_PREFIX,
    ROUTE_HEARTBEAT_SECONDS,
    ROUTE_TTL_SECONDS,
    RouteKind,
    RouteTable,
    metric_route_key,
    name_route,
    name_route_prefix,
    parse_route,
    project_route,
    redis_route_key,
    released_route_key,
    routes_for,
)
from rhesis.backend.app.services.connector.schemas import (
    ConnectorMessageType,
    EnvironmentConnectionStatus,
    ExecuteMetricMessage,
    ExecuteProbeMessage,
    ExecuteTestMessage,
    FunctionMetadata,
    MetricMetadata,
    ProbeMetadata,
    RegisterMessage,
    WebSocketConnectionContext,
)
from rhesis.backend.app.services.connector.sdk_version import needs_sdk_update, sdk_update_reason
from rhesis.backend.app.services.connector.session import DbSessionFactory, resolve_session
from rhesis.environments import is_valid_environment

# Registering syncs endpoints and metrics into the project: the same permission
# the connector's HTTP routes need through the route backstop.
REGISTER_PERMISSION = "connector:create"

logger = logging.getLogger(__name__)

# Routing/connection keys are written with a 30s TTL, so a heartbeat must refresh
# well inside that. Jitter only ever SHORTENS the wait (never lengthens it), which
# de-synchronises the per-connection loops without risking key expiry: the slowest
# possible tick stays at the full interval.
_HEARTBEAT_INTERVAL = ROUTE_HEARTBEAT_SECONDS
_HEARTBEAT_JITTER = 0.3

_EXECUTE_TEST_EXTRA_KEYS = frozenset(
    {
        "parameters",
        "experiment_parameters",
        "parameter_version",
        "parameter_experiment_id",
        "parameter_source",
        "parameter_source_environment",
        "parameter_source_label",
        "parameter_schema",
        "test_parameters",
    }
)


def _extract_execute_test_message_extras(request: Dict[str, Any]) -> Dict[str, Any]:
    """Pull optional ExecuteTestMessage fields from an RPC payload."""
    return {k: request[k] for k in _EXECUTE_TEST_EXTRA_KEYS if k in request}


NO_PROJECT_REASON = "This API key has no project. Use a project-scoped API key."
PROJECT_MISMATCH_REASON = "project_id does not match the API key's project."
PROJECT_DENIED_REASON = "The API key's project is not accessible."


class RegistrationRejected(Exception):
    """A connection that may not register; the router closes its socket with 1008.

    The message is the close reason, so it stays under the 123-byte limit.
    """


def _may_register(context: WebSocketConnectionContext, project_id, db: Session) -> bool:
    """Whether the connection's principal holds :data:`REGISTER_PERMISSION` in the project.

    Fails closed when the connection carries no principal.
    """
    from rhesis.backend.app.auth.rbac import authorize

    principal = context.principal
    if principal is None:
        return False
    return authorize(principal, REGISTER_PERMISSION, project_id=project_id, db=db)


def _register_scope(context: WebSocketConnectionContext, message: Dict[str, Any]) -> tuple:
    """The (project_id, environment) a register frame binds to.

    The project is the API key's. A frame may name it, but only to confirm it. An SDK below
    the minimum is refused with the version to install.
    """
    project_id = context.token_project_id
    if not project_id:
        raise RegistrationRejected(NO_PROJECT_REASON)
    requested = message.get("project_id")
    if requested and str(requested) != project_id:
        raise RegistrationRejected(PROJECT_MISMATCH_REASON)

    environment = str(message.get("environment") or EndpointEnvironment.DEVELOPMENT.value).lower()
    if not is_valid_environment(environment):
        raise RegistrationRejected(f"Unknown environment '{environment[:40]}'.")
    if needs_sdk_update(message.get("sdk_version")):
        raise RegistrationRejected(sdk_update_reason(message.get("sdk_version")))
    return project_id, environment


class ConnectionManager(CallTrackingMixin):
    """Manages WebSocket connections with SDK clients."""

    def __init__(self):
        """Initialize connection manager."""
        # Generate unique worker ID using hostname + UUID
        # Format: backend@hostname-uuid (e.g., backend@server1-a1b2c3d4)
        # UUID ensures true uniqueness even with rapid process restarts
        # Note: We don't use CELERY_WORKER_NAME as it's only set for Celery workers,
        # not backend processes. Backend and Celery are separate process types.
        import socket
        import uuid

        short_uuid = str(uuid.uuid4())[:8]  # First 8 chars sufficient for uniqueness
        self.worker_id = f"backend@{socket.gethostname()}-{short_uuid}"

        # --- Transport layer (connection-id keyed) ---
        self._connections: Dict[str, WebSocket] = {}
        self._contexts: Dict[str, WebSocketConnectionContext] = {}

        # --- Routing layer ---
        # project:env, and each function and metric in it -> the connections
        # serving it (see routes.py)
        self._routes = RouteTable()
        # connection_id -> the project:env keys it registered for
        self._connection_projects: Dict[str, set] = {}

        # Org-scoped metric routing: connection_id -> set of (org_id, metric_name).
        # Mirrors what is written under ``ws:metric:{org}:{name}`` in Redis so
        # the heartbeat loop and disconnect cleanup can keep those keys in sync.
        self._connection_metric_keys: Dict[str, set] = {}

        # --- Result layer ---
        self._test_results: Dict[str, Dict[str, Any]] = {}
        self._metric_results: Dict[str, Dict[str, Any]] = {}
        # Events for instant notification when results arrive
        self._result_events: Dict[str, asyncio.Event] = {}
        # run_id -> the call it answers, per kind (TEST, METRIC), for calls
        # dispatched here. Calls are also recorded in Redis (``ws:call:*``) so any
        # replica can accept their result. The scope check in CallTrackingMixin is
        # the tenant boundary against result injection.
        self._pending: Dict[str, Dict[str, PendingCall]] = {TEST: {}, METRIC: {}, PROBE: {}}
        self._last_prune = 0.0
        # Connections whose SDK asked for result acks in its register message.
        self._ack_connections: set = set()

        # Cancelled/timed-out run tracking (prevents storing late results)
        self._cancelled_tests: OrderedDict = OrderedDict()
        self._cancelled_metrics: OrderedDict = OrderedDict()

        # Track background tasks to prevent silent failures
        self._background_tasks: set = set()
        self._rpc_listener_task: Optional[asyncio.Task] = None

        # Track heartbeat tasks for each connection
        self._heartbeat_tasks: Dict[str, asyncio.Task] = {}

    def get_connection_key(self, project_id: str, environment: str) -> str:
        """
        Generate connection key.

        Args:
            project_id: Project identifier
            environment: Environment name

        Returns:
            Connection key string (with environment normalized to lowercase)
        """
        return project_route(project_id, environment)

    def _serving_connection(self, route: str) -> Optional[str]:
        """The local connection that gets calls for *route*, if one is up."""
        conn_id = self._routes.owner(route)
        return conn_id if conn_id in self._connections else None

    def _track_background_task(self, coro) -> asyncio.Task:
        """
        Create and track a background task to prevent silent failures.

        Args:
            coro: Coroutine to run as background task

        Returns:
            Created task
        """
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

        # Add exception handler to log errors
        def log_exception(t: asyncio.Task) -> None:
            try:
                t.result()
            except asyncio.CancelledError:
                # Expected during shutdown, not an error
                pass
            except Exception as e:
                logger.error(f"Background task failed: {e}", exc_info=True)

        task.add_done_callback(log_exception)
        return task

    def start_rpc_listener(self) -> None:
        """Start the RPC listener as a tracked background task."""
        self._rpc_listener_task = self._track_background_task(self._listen_for_rpc_requests())

    async def stop_rpc_listener(self) -> None:
        """Cancel the RPC listener and wait for it to exit.

        Call before closing Redis: a listener left running reads from the closed
        connection and fails on every iteration.
        """
        task, self._rpc_listener_task = self._rpc_listener_task, None
        if task is None or task.done():
            return
        task.cancel()
        # asyncio.wait, not `await task`: the latter re-raises the task's
        # CancelledError here, which can't be told apart from our own cancellation.
        await asyncio.wait({task})

    async def connect(
        self,
        connection_id: str,
        context: WebSocketConnectionContext,
        websocket: WebSocket,
    ) -> None:
        """Register a new WebSocket connection.

        Stores the websocket and its immutable context.  A connection-level
        Redis key (``ws:conn:{connection_id}``) is created immediately so
        that other instances can route connection-scoped calls (e.g.
        metrics) here.  Project routing is set up later when a ``register``
        message arrives.

        Args:
            connection_id: Unique identifier for this connection.
            context: Immutable authentication context.
            websocket: The accepted WebSocket.
        """
        self._connections[connection_id] = websocket
        self._contexts[connection_id] = context
        self._connection_projects[connection_id] = set()

        if redis_manager.is_available:
            try:
                await redis_manager.client.setex(f"ws:conn:{connection_id}", 30, self.worker_id)
            except Exception as e:
                logger.warning(f"Failed to set Redis conn key for {connection_id}: {e}")

        heartbeat = self._track_background_task(self._heartbeat_loop(connection_id))
        self._heartbeat_tasks[connection_id] = heartbeat

        logger.info(f"Connected: connection_id={connection_id}")

    def disconnect_by_connection_id(self, connection_id: str) -> None:
        """Disconnect and clean up all state for a connection.

        Cancels the heartbeat, removes the connection-level Redis key, and
        drops this connection from every route it served. Another connection
        serving the same function (a replica, or a reconnected SDK) takes over.
        Calls in flight on it keep waiting for a connection of the same scope
        (see ``CallTrackingMixin``).
        """
        logger.info(f"Disconnected: connection_id={connection_id}")

        # Cancel the per-connection heartbeat first
        heartbeat = self._heartbeat_tasks.pop(connection_id, None)
        if heartbeat and not heartbeat.done():
            heartbeat.cancel()

        self._connections.pop(connection_id, None)
        self._contexts.pop(connection_id, None)
        self._ack_connections.discard(connection_id)

        self._connection_projects.pop(connection_id, None)
        released = self._routes.remove_connection(connection_id)
        metric_keys = self._connection_metric_keys.pop(connection_id, set())

        if redis_manager.is_available:
            try:
                self._track_background_task(
                    self._cleanup_redis_for_connection(connection_id, released, metric_keys)
                )
            except Exception as e:
                logger.warning(f"Failed to schedule Redis cleanup for {connection_id}: {e}")

    async def _release_redis_routes(self, routes: set) -> None:
        """Mirror routes a connection stopped serving into Redis.

        A route another local connection still serves stays ours. Otherwise its
        key is deleted while it still names this replica; a replica with another
        connection for it claims it on its next heartbeat.
        """
        client = redis_manager.client
        for route in routes:
            key = redis_route_key(route)
            if self._serving_connection(route):
                await refresh_if_ours(client, key, self.worker_id, ROUTE_TTL_SECONDS)
                continue
            if await compare_and_delete(client, key, self.worker_id):
                # Lets a dispatch wait for another replica's claim instead of failing.
                await client.setex(
                    released_route_key(route), ROUTE_HEARTBEAT_SECONDS + 1, self.worker_id
                )
            # A re-register may have taken the route while the delete was in flight.
            if self._serving_connection(route):
                await refresh_if_ours(client, key, self.worker_id, ROUTE_TTL_SECONDS)

    async def _cleanup_redis_for_connection(
        self, connection_id: str, routes: set, metric_keys: set
    ) -> None:
        """Remove the Redis keys of a disconnected connection.

        Deletes the connection-level key, releases its routes, and hands each
        org-scoped metric key that still points here to another local connection
        with that metric, if there is one.
        """
        client = redis_manager.client
        try:
            await client.delete(f"ws:conn:{connection_id}")
            await self._release_redis_routes(routes)
            for org_id, metric_name in metric_keys:
                key = metric_route_key(org_id, metric_name)
                if not await compare_and_delete(client, key, connection_id):
                    continue
                heir = self._local_metric_connection(org_id, metric_name)
                if heir:
                    await refresh_if_ours(client, key, heir, ROUTE_TTL_SECONDS)
            logger.debug(
                f"Cleaned Redis for connection {connection_id} "
                f"({len(routes)} route(s), {len(metric_keys)} metric key(s))"
            )
        except Exception as e:
            logger.warning(f"Failed to clean Redis for {connection_id}: {e}")

    def _local_metric_connection(self, org_id: str, metric_name: str) -> Optional[str]:
        """A live local connection that registered *metric_name* for *org_id*."""
        for conn_id, keys in self._connection_metric_keys.items():
            if (org_id, metric_name) in keys and conn_id in self._connections:
                return conn_id
        return None

    async def _heartbeat_loop(self, connection_id: str) -> None:
        """Refresh Redis keys for a connection and its project routes.

        Runs roughly every ``_HEARTBEAT_INTERVAL`` seconds while the connection is
        alive. Refreshes the connection-level key (``ws:conn:{connection_id}``) and
        every project routing key registered through this connection.

        The interval is jittered because there is one of these loops per connected
        SDK. Sleeping a fixed 10s makes every loop that started together stay in
        lockstep forever, so with tens of endpoints -- which is what happens when
        they all reconnect after a backend restart -- each tick fires a synchronised
        burst of setex calls that saturates the Redis pool and queues test-result
        publishing behind it. Spreading them keeps the load flat.
        """
        try:
            while connection_id in self._connections:
                await asyncio.sleep(_HEARTBEAT_INTERVAL * random.uniform(1 - _HEARTBEAT_JITTER, 1))

                if connection_id not in self._connections:
                    break

                if not redis_manager.is_available:
                    continue

                try:
                    await redis_manager.client.setex(
                        f"ws:conn:{connection_id}",
                        30,
                        self.worker_id,
                    )
                    await self._refresh_routes(connection_id)
                    logger.debug(f"Heartbeat refreshed for {connection_id}")
                except Exception as e:
                    logger.warning(f"Heartbeat failed for {connection_id}: {e}")

        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Unexpected error in heartbeat for {connection_id}: {e}")

    async def _refresh_routes(self, connection_id: str) -> None:
        """Refresh the routing keys this connection still owns.

        Only routes this connection is the newest local server of: after a
        reconnect the old socket can linger until its teardown. A missing key is
        claimed, which is how a replica takes over a route another one released.
        """
        client = redis_manager.client
        for route in self._routes.routes_of(connection_id):
            if self._routes.owner(route) == connection_id:
                await refresh_if_ours(
                    client, redis_route_key(route), self.worker_id, ROUTE_TTL_SECONDS
                )
        for org_id, metric_name in self._connection_metric_keys.get(connection_id, set()):
            await refresh_if_ours(
                client, metric_route_key(org_id, metric_name), connection_id, ROUTE_TTL_SECONDS
            )

    async def _register_routes(
        self,
        connection_id: str,
        project_key: str,
        functions: List[FunctionMetadata],
        metrics: List[MetricMetadata],
        probes: List[ProbeMetadata] = (),
    ) -> None:
        """Route the project and each registered function, metric and probe to this connection.

        The newest registration of a name gets its calls. Other connections keep
        their routes and take a name back when this one leaves. A register frame
        replaces what this connection registered before in the project.
        """
        function_names = {f.name for f in functions}
        other_routes = (
            {project_key}
            | routes_for(project_key, RouteKind.METRIC, {m.name for m in metrics})
            | routes_for(project_key, RouteKind.PROBE, {p.name for p in probes})
        )
        wanted = other_routes | routes_for(project_key, RouteKind.FUNCTION, function_names)
        dropped = {
            route
            for route in self._routes.routes_of(connection_id)
            if (route == project_key or route.startswith(f"{project_key}:")) and route not in wanted
        }
        for route in dropped:
            self._routes.discard(route, connection_id)

        for route in other_routes:
            self._routes.add(route, connection_id)
        for name in sorted(function_names):
            route = name_route(project_key, RouteKind.FUNCTION, name)
            previous = self._routes.add(route, connection_id)
            if previous in self._connections:
                self._warn_if_other_app(project_key, name, previous, connection_id, function_names)
        self._connection_projects.setdefault(connection_id, set()).add(project_key)
        logger.info(
            f"Registered {len(functions)} function(s) and {len(metrics)} metric(s) "
            f"for {project_key} on connection {connection_id}"
        )

        if not redis_manager.is_available:
            return
        try:
            for route in wanted:
                await redis_manager.client.setex(
                    redis_route_key(route), ROUTE_TTL_SECONDS, self.worker_id
                )
            await self._release_redis_routes(dropped)
        except Exception as e:
            logger.error(f"Failed to set Redis routing for {project_key}: {e}")

    def _warn_if_other_app(
        self,
        project_key: str,
        name: str,
        previous: str,
        connection_id: str,
        function_names: set,
    ) -> None:
        """Warn when a function name moves to a connection that registers other functions.

        Replicas of one app register the same functions, so only a different set
        means two apps share the name.
        """
        prefix = name_route_prefix(project_key, RouteKind.FUNCTION)
        if self._routes.names_of(previous, prefix) == function_names:
            return
        logger.warning(
            f"Function '{name}' in {project_key} is now served by connection "
            f"{connection_id}. Connection {previous} registers it too, alongside other "
            f"functions, and serves it again if {connection_id} disconnects. "
            f"Give each app's functions their own names."
        )

    async def _register_metric_routing(
        self,
        connection_id: str,
        organization_id: Optional[str],
        metrics: List[Any],
    ) -> None:
        """Write ``ws:metric:{org}:{name}`` routing keys for a connection.

        Each key maps a (organization, metric_name) pair to the
        ``connection_id`` that currently hosts the metric. The Celery
        worker uses this lookup for metric dispatch when the evaluation
        has no project and environment to route by.

        The key value is ``connection_id`` (not ``worker_id``) so the
        existing connection-scoped RPC path (``ws:conn:{connection_id}``)
        handles cross-instance routing.

        Args:
            connection_id: WebSocket connection identifier.
            organization_id: Organization owning the connection (from the
                immutable auth context).
            metrics: List of metric metadata objects (each with a ``name``).
        """
        if not metrics or not organization_id:
            return

        tracked = self._connection_metric_keys.setdefault(connection_id, set())
        for m in metrics:
            metric_name = getattr(m, "name", None) or (
                m.get("name") if isinstance(m, dict) else None
            )
            if not metric_name:
                continue
            tracked.add((organization_id, metric_name))

        if not redis_manager.is_available:
            return

        try:
            for org_id, metric_name in tracked:
                await redis_manager.client.setex(
                    metric_route_key(org_id, metric_name),
                    ROUTE_TTL_SECONDS,
                    connection_id,
                )
            logger.info(
                f"Registered {len(tracked)} org-scoped metric route(s) "
                f"for connection {connection_id} (org={organization_id})"
            )
        except Exception as e:
            logger.warning(f"Failed to set ws:metric:* keys for connection {connection_id}: {e}")

    def has_local_route(self, project_id: str, environment: str, function_name: str) -> bool:
        """Whether a connection on this instance serves *function_name* in project:env."""
        key = self.get_connection_key(project_id, environment)
        return (
            self._serving_connection(name_route(key, RouteKind.FUNCTION, function_name)) is not None
        )

    async def send_test_request(
        self,
        project_id: str,
        environment: str,
        test_run_id: str,
        function_name: str,
        inputs: Dict[str, Any],
        execute_extras: Dict[str, Any] | None = None,
        timeout: Optional[float] = None,
    ) -> bool:
        """Send test execution request to the connection serving *function_name*.

        Records the dispatching connection and its scope so that a matching
        test_result is only accepted from a connection of that scope.

        Returns:
            True if message sent successfully, False otherwise.
        """
        key = self.get_connection_key(project_id, environment)
        route = name_route(key, RouteKind.FUNCTION, function_name)
        conn_id = self._serving_connection(route)
        if not conn_id:
            logger.debug(f"No local connection serves {function_name} in {key}")
            return False
        websocket = self._connections[conn_id]

        message = ExecuteTestMessage(
            test_run_id=test_run_id,
            function_name=function_name,
            inputs=inputs,
            **(execute_extras or {}),
        )

        # Bind before sending so a fast test_result reply can never slip
        # through before the scope check has the call recorded.
        self._register_call(TEST, test_run_id, conn_id, timeout, project_key=key, route=route)
        try:
            await websocket.send_json(message.model_dump())
            logger.info(f"Sent test request to {key}: {function_name}")
            return True
        except Exception as e:
            # Roll back the binding — the message was never delivered.
            self._release_pending(TEST, test_run_id)
            logger.error(f"Error sending test request to {key}: {e}")
            return False

    async def send_and_await_result(
        self,
        project_id: str,
        environment: str,
        test_run_id: str,
        function_name: str,
        inputs: Dict[str, Any],
        timeout: float = 30.0,
        execute_extras: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Send test request and wait for the result using an asyncio.Event.

        Returns:
            Result dictionary or an error dict on timeout / send failure.
        """
        event = asyncio.Event()
        self._result_events[test_run_id] = event

        try:
            sent = await self.send_test_request(
                project_id,
                environment,
                test_run_id,
                function_name,
                inputs,
                execute_extras=execute_extras,
                timeout=timeout,
            )
            if not sent:
                return {
                    "error": "send_failed",
                    "details": "Failed to send message to SDK",
                }

            given_up = await self._wait_for_result(TEST, test_run_id, event, timeout)
            if given_up is not None:
                self.cleanup_test_result(test_run_id)
                return given_up

            result = self._test_results.get(test_run_id)
            if result:
                logger.debug(f"Received SDK result for {test_run_id}")
                self.cleanup_test_result(test_run_id)
                return result

            return {
                "error": "send_failed",
                "details": "Event fired but no result stored",
            }

        except asyncio.TimeoutError:
            self.cleanup_test_result(test_run_id)
            logger.error(f"Timeout waiting for SDK result: {test_run_id}")
            return {"error": "timeout"}

        finally:
            self._result_events.pop(test_run_id, None)

    # --- Metric dispatch (connection-scoped, no project:env needed) ---

    async def send_metric_by_connection(
        self,
        connection_id: str,
        metric_run_id: str,
        metric_name: str,
        inputs: Dict[str, Any],
        timeout: Optional[float] = None,
    ) -> bool:
        """Send a metric request directly to a connection_id.

        Returns True if sent, False if the connection is not local.
        """
        websocket = self._connections.get(connection_id)
        if not websocket:
            logger.debug(f"No local WebSocket for connection {connection_id}")
            return False

        message = ExecuteMetricMessage(
            metric_run_id=metric_run_id,
            metric_name=metric_name,
            inputs=inputs,
        )

        self._register_call(METRIC, metric_run_id, connection_id, timeout, metric_name=metric_name)
        try:
            await websocket.send_json(message.model_dump())
            logger.info(f"Sent metric request to conn:{connection_id}: {metric_name}")
            return True
        except Exception as e:
            self._release_pending(METRIC, metric_run_id)
            logger.error(f"Error sending metric to conn:{connection_id}: {e}")
            return False

    async def send_and_await_metric_by_connection(
        self,
        connection_id: str,
        metric_run_id: str,
        metric_name: str,
        inputs: Dict[str, Any],
        timeout: float = 30.0,
    ) -> Dict[str, Any]:
        """Send metric request by connection_id and await the result.

        Returns:
            Result dictionary or an error dict on timeout / send failure.
        """
        event = asyncio.Event()
        self._result_events[metric_run_id] = event

        try:
            sent = await self.send_metric_by_connection(
                connection_id,
                metric_run_id,
                metric_name,
                inputs,
                timeout=timeout,
            )
            if not sent:
                return {
                    "error": "send_failed",
                    "details": (
                        f"Failed to send metric message to SDK (connection {connection_id})"
                    ),
                }

            given_up = await self._wait_for_result(METRIC, metric_run_id, event, timeout)
            if given_up is not None:
                self.cleanup_metric_result(metric_run_id)
                return given_up

            result = self._metric_results.get(metric_run_id)
            if result:
                logger.debug(f"Received metric result for {metric_run_id}")
                self.cleanup_metric_result(metric_run_id)
                return result

            return {
                "error": "send_failed",
                "details": "Event fired but no metric result stored",
            }

        except asyncio.TimeoutError:
            self.cleanup_metric_result(metric_run_id)
            logger.error(f"Timeout waiting for metric result: {metric_run_id}")
            return {"error": "timeout"}

        finally:
            self._result_events.pop(metric_run_id, None)

    def _resolve_test_result(
        self, test_run_id: str, result: Dict[str, Any], publish: bool = True
    ) -> None:
        """Store a test result and wake up any waiting coroutine."""
        if test_run_id in self._cancelled_tests:
            logger.warning(f"Ignoring late result for cancelled test run: {test_run_id}")
            return

        logger.debug(
            "Received test result from SDK: %s (status: %s)",
            test_run_id,
            result.get("status", "unknown"),
        )

        self._test_results[test_run_id] = result

        # Wake up the local waiter (instant notification)
        event = self._result_events.get(test_run_id)
        if event:
            event.set()

        # Publish to Redis for cross-instance waiters
        if publish and redis_manager.is_available:
            try:
                self._track_background_task(self._publish_rpc_response(test_run_id, result))
            except Exception as e:
                logger.error(
                    f"Failed to schedule RPC response publish: {e}",
                    exc_info=True,
                )

        # No local waiter means nothing ever reads this back out of the dict: the
        # worker waits over Redis, and the publish task holds its own reference to
        # ``result``. Discard here rather than inside that task so the entry cannot
        # outlive a scheduling failure, an unavailable Redis, or a failed publish --
        # ``cleanup_test_result`` is only ever reached from the local-WebSocket path,
        # so anything left here leaks the full payload for the life of the process.
        if event is None:
            self._test_results.pop(test_run_id, None)

    async def _publish_rpc_response(self, run_id: str, result: Dict[str, Any]) -> None:
        """Publish RPC response to Redis for cross-instance waiters."""
        try:
            channel = f"ws:rpc:response:{run_id}"
            await redis_manager.client.publish(channel, json.dumps(result))
            logger.debug(f"Published RPC response: {run_id}")
        except Exception as e:
            logger.error(
                f"Failed to publish RPC response for {run_id}: {e}",
                exc_info=True,
            )

    def _resolve_metric_result(
        self, metric_run_id: str, result: Dict[str, Any], publish: bool = True
    ) -> None:
        """Store a metric result and wake up any waiting coroutine."""
        if metric_run_id in self._cancelled_metrics:
            logger.warning(f"Ignoring late result for cancelled metric run: {metric_run_id}")
            return

        logger.info(
            f"Received metric result from SDK: {metric_run_id} "
            f"(status: {result.get('status', 'unknown')})"
        )
        self._metric_results[metric_run_id] = result

        event = self._result_events.get(metric_run_id)
        if event:
            event.set()

        if publish and redis_manager.is_available:
            try:
                self._track_background_task(self._publish_rpc_response(metric_run_id, result))
            except Exception as e:
                logger.error(
                    f"Failed to publish metric RPC response: {e}",
                    exc_info=True,
                )

        # See _resolve_test_result: with no local waiter this entry is unreachable.
        if event is None:
            self._metric_results.pop(metric_run_id, None)

    def _resolve_probe_result(
        self, probe_run_id: str, result: Dict[str, Any], publish: bool = True
    ) -> None:
        """Hand a probe result to the worker waiting on it. Probes are only called from
        workers, so there is never a local waiter."""
        if publish and redis_manager.is_available:
            self._track_background_task(self._publish_rpc_response(probe_run_id, result))

    def get_metric_result(self, metric_run_id: str) -> Optional[Dict[str, Any]]:
        """Get metric result if available (non-destructive)."""
        return self._metric_results.get(metric_run_id)

    def cleanup_metric_result(self, metric_run_id: str) -> None:
        """
        Remove a metric result from memory and mark as cancelled to prevent memory leaks.

        Should be called when a metric times out, errors, or is no longer needed.
        Marking as cancelled prevents late-arriving results from being stored.

        Args:
            metric_run_id: Metric run identifier to clean up
        """
        # Mark as cancelled to prevent late results from being stored
        self._cancelled_metrics[metric_run_id] = True
        self._release_pending(METRIC, metric_run_id)

        # Remove any existing result
        if metric_run_id in self._metric_results:
            del self._metric_results[metric_run_id]
            logger.debug(f"Cleaned up metric result: {metric_run_id}")
        else:
            logger.debug(f"Marked metric run as cancelled: {metric_run_id}")

        # Periodic cleanup if the cancelled set grows too large
        if len(self._cancelled_metrics) > 10000:
            self._cleanup_old_cancelled_metrics()

    def get_test_result(self, test_run_id: str) -> Optional[Dict[str, Any]]:
        """
        Get test result if available (non-destructive).

        Note: This method does not delete the result. Callers must explicitly
        call cleanup_test_result() when done to prevent memory leaks.

        Args:
            test_run_id: Test run identifier

        Returns:
            Test result dict if available, None otherwise
        """
        return self._test_results.get(test_run_id)

    def cleanup_test_result(self, test_run_id: str) -> None:
        """
        Remove a test result from memory and mark as cancelled to prevent memory leaks.

        This should be called when a test times out, errors, or is no longer needed.
        Marking as cancelled prevents late-arriving results from being stored.

        Args:
            test_run_id: Test run identifier to clean up
        """
        # Mark as cancelled to prevent late results from being stored
        self._cancelled_tests[test_run_id] = True

        # Release the pending-call binding so the dict doesn't grow unboundedly.
        self._release_pending(TEST, test_run_id)

        # Remove any existing result
        if test_run_id in self._test_results:
            del self._test_results[test_run_id]
            logger.debug(f"Cleaned up test result: {test_run_id}")
        else:
            logger.debug(f"Marked test run as cancelled: {test_run_id}")

        # Perform periodic cleanup if the cancelled set grows too large
        # This prevents unbounded memory growth from the cancelled tests set
        if len(self._cancelled_tests) > 10000:
            self._cleanup_old_cancelled_tests()

    def _trim_cancelled(self, cancelled: OrderedDict, keep: int, label: str) -> OrderedDict:
        """Trim cancelled run entries, keeping only the newest items."""
        cancelled_items = list(cancelled.items())
        trimmed = OrderedDict(cancelled_items[-keep:])
        removed_count = len(cancelled_items) - len(trimmed)
        logger.info(
            f"Cleaned up old cancelled {label}. Removed {removed_count} entries, kept {keep}"
        )
        return trimmed

    def _cleanup_old_cancelled_tests(self) -> None:
        """
        Clean up old cancelled test entries to prevent unbounded memory growth.

        Keeps only the most recent 5000 entries. This is called when the dict
        grows beyond 10000 entries to trim it back down to a reasonable size.
        """
        self._cancelled_tests = self._trim_cancelled(
            cancelled=self._cancelled_tests,
            keep=5000,
            label="tests",
        )

    def _cleanup_old_cancelled_metrics(self) -> None:
        """
        Clean up old cancelled metric entries to prevent unbounded memory growth.

        Keeps only the most recent 5000 entries. This is called when the dict
        grows beyond 10000 entries to trim it back down to a reasonable size.
        """
        self._cancelled_metrics = self._trim_cancelled(
            cancelled=self._cancelled_metrics,
            keep=5000,
            label="metrics",
        )

    async def live_routes(self, project_id: str) -> set:
        """The project's routes some connection serves, on this replica or another one."""
        prefix = f"{project_id}:"
        routes = {r for r in self._routes.routes_under(prefix) if self._serving_connection(r)}
        if redis_manager.is_available:
            try:
                match = f"{redis_route_key(prefix)}*"
                async for key in redis_manager.client.scan_iter(match=match, count=100):
                    routes.add(key[len(REDIS_ROUTE_PREFIX) :])
            except Exception as e:
                logger.warning(f"Failed to read routes of project {project_id} from Redis: {e}")
        return routes

    async def served_names(self, project_id: str, environment: str) -> tuple:
        """Function names served in project:env, and metric names served in the project."""
        functions, metrics = set(), set()
        for route in await self.live_routes(project_id):
            parsed = parse_route(project_id, route)
            if parsed is None or parsed.name is None:
                continue
            if parsed.kind == RouteKind.METRIC:
                metrics.add(parsed.name)
            elif parsed.kind == RouteKind.FUNCTION and parsed.environment == environment.lower():
                functions.add(parsed.name)
        return functions, metrics

    async def served_probes(self, project_id: str, environment: str) -> set:
        """Probe names some connection serves in project:env."""
        return {
            parsed.name
            for route in await self.live_routes(project_id)
            if (parsed := parse_route(project_id, route)) is not None
            and parsed.kind == RouteKind.PROBE
            and parsed.environment == environment.lower()
        }

    async def environment_statuses(
        self, project_id: str, environments: List[str]
    ) -> List[EnvironmentConnectionStatus]:
        """Whether an SDK is connected in each environment, and the functions served there.

        Reads Redis, so connections on every replica count.
        """
        connected: set = set()
        functions: Dict[str, set] = {}
        for route in await self.live_routes(project_id):
            parsed = parse_route(project_id, route)
            if parsed is None:
                continue
            if parsed.kind is None:
                connected.add(parsed.environment)
            elif parsed.kind == RouteKind.FUNCTION:
                functions.setdefault(parsed.environment, set()).add(parsed.name)
        return [
            EnvironmentConnectionStatus(
                environment=env,
                connected=env in connected,
                functions=sorted(functions.get(env, set())),
            )
            for env in environments
        ]

    async def is_connected(self, project_id: str, environment: str) -> bool:
        """Check if a project:environment has an active connection.

        Checks local routing table first, then the ``ws:routing:`` key
        in Redis for connections on other instances.
        """
        key = self.get_connection_key(project_id, environment)

        if self._serving_connection(key):
            return True

        if redis_manager.is_available:
            try:
                exists = await redis_manager.client.exists(f"ws:routing:{key}")
                return exists > 0
            except Exception as e:
                logger.warning(f"Failed to check Redis for routing {key}: {e}")

        return False

    def _resolve_project_for_connection(self, connection_id: str) -> tuple:
        """Return (project_id, environment) for a registered connection.

        Returns empty strings if the connection has no project routing.
        """
        project_keys = self._connection_projects.get(connection_id, set())
        if project_keys:
            pk = next(iter(project_keys))
            if ":" in pk:
                return pk.split(":", 1)
        return ("", "")

    async def _handle_register_message(
        self,
        connection_id: str,
        message: Dict[str, Any],
        db: Optional[Session] = None,
        db_factory: Optional[DbSessionFactory] = None,
        organization_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Authorize a register frame, add routing, and sync endpoints/metrics.

        The connection binds to its API key's project. Raises
        :class:`RegistrationRejected` when the key has no project, the frame names
        another one, or the project is not accessible.

        Authorization and the sync share one session so they stay in a single
        transaction, as they did when the router opened the session per message.
        """
        context = self._contexts.get(connection_id)
        if context is None:
            raise RegistrationRejected("Connection is not authenticated.")
        project_id, environment = _register_scope(context, message)
        message = {**message, "project_id": project_id, "environment": environment}

        try:
            registration = RegisterMessage(**message)
        except ValidationError as e:
            # Keep what the connection registered before; a bad frame changes nothing.
            logger.error(f"Invalid register message on connection {connection_id}: {e}")
            return {
                "type": "registered",
                "status": "error",
                "error": "Invalid register message",
                "project_id": project_id,
                "environment": environment,
            }
        functions, metrics = registration.functions, registration.metrics
        probes = registration.probes

        with resolve_session(db, db_factory) as session:
            await self._authorize_registration(
                connection_id=connection_id, project_id=project_id, db=session
            )
            await self._register_routes(
                connection_id,
                self.get_connection_key(project_id, environment),
                functions,
                metrics,
                probes,
            )
            await self._register_metric_routing(
                connection_id=connection_id,
                organization_id=organization_id,
                metrics=metrics,
            )
            # Other apps in the project keep their endpoints and metrics active.
            served_functions, served_metrics = await self.served_names(project_id, environment)
            from rhesis.backend.app.services.dev_run.code_version import remember_agent

            await remember_agent(
                project_id,
                environment,
                registration.sdk_version,
                registration.code,
                [probe.model_dump() for probe in probes],
            )
            response = await message_handler.handle_register_message(
                project_id=project_id,
                environment=environment,
                message=message,
                db=session,
                organization_id=organization_id,
                user_id=user_id,
                served_functions=served_functions,
                served_metrics=served_metrics,
            )
        response["project_id"] = project_id
        response["environment"] = environment
        return response

    async def handle_message(
        self,
        connection_id: str = "",
        message: Dict[str, Any] | None = None,
        db: Optional[Session] = None,
        db_factory: Optional[DbSessionFactory] = None,
        organization_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Handle incoming WebSocket message from SDK.

        A ``register`` message binds the connection to its API key's project
        (see ``_handle_register_message``). For other messages the project and
        environment are resolved from the routing table.

        Callers pass ``db_factory`` rather than an open ``db`` so that the
        message types that need no database never pay for a session. Only
        ``register`` and late validation results open one.

        Returns:
            Response message to send back, or None if no response needed.
        """
        if message is None:
            message = {}

        message_type = message.get("type")

        msg_project_id = message.get("project_id", "")
        msg_environment = message.get("environment", "")

        if not msg_project_id and connection_id:
            msg_project_id, msg_environment = self._resolve_project_for_connection(connection_id)

        logger.debug(
            "Processing message type: %s from connection=%s (%s:%s)",
            message_type,
            connection_id or "rpc",
            msg_project_id,
            msg_environment,
        )

        if message_type == ConnectorMessageType.REGISTER:
            response = await self._handle_register_message(
                connection_id=connection_id,
                message=message,
                db=db,
                db_factory=db_factory,
                organization_id=organization_id,
                user_id=user_id,
            )
            # Registration awaits the database; the socket may have closed meanwhile.
            if connection_id in self._connections and message.get("result_ack") is True:
                self._ack_connections.add(connection_id)
            # Tells the SDK this backend acks results, so it may wait for acks.
            if response is not None:
                response["result_ack"] = True
            return response

        elif message_type == ConnectorMessageType.TEST_RESULT:
            test_run_id = message.get("test_run_id")
            ack = None
            if test_run_id:
                # Every dispatch records the call first (send_test_request and the
                # RPC path), so a result for no known call is never resolved.
                accepted, ack = await self._accept_result(TEST, test_run_id, connection_id, message)
                if not accepted:
                    return ack

            await message_handler.handle_test_result_message(
                msg_project_id,
                msg_environment,
                message,
                db=db,
                db_factory=db_factory,
            )
            return ack

        elif message_type == ConnectorMessageType.METRIC_RESULT:
            metric_run_id = message.get("metric_run_id")
            if not metric_run_id:
                return None
            _, ack = await self._accept_result(METRIC, metric_run_id, connection_id, message)
            return ack

        elif message_type == ConnectorMessageType.PROBE_RESULT:
            probe_run_id = message.get("probe_run_id")
            if not probe_run_id:
                return None
            _, ack = await self._accept_result(PROBE, probe_run_id, connection_id, message)
            return ack

        elif message_type == ConnectorMessageType.PONG:
            await message_handler.handle_pong_message(msg_project_id, msg_environment)
            return None

        else:
            logger.warning(f"Unknown message type: {message_type}")
            return None

    async def _authorize_registration(
        self,
        connection_id: str,
        project_id: str,
        db: Optional[Session] = None,
    ) -> None:
        """Authorize this connection to register for the project.

        The key's owner needs the same project access the REST API asks of a
        project-scoped key (membership, or org-wide access), plus
        :data:`REGISTER_PERMISSION`.

        Raises:
            RegistrationRejected: The project is missing or not accessible.
        """
        context = self._contexts.get(connection_id)
        if not context:
            logger.error(f"No context for connection {connection_id}")
            raise RegistrationRejected("Connection is not authenticated.")

        auth_org_id = context.organization_id
        auth_user_id = context.user_id

        # Fail closed. Without a session, or without an authenticated org and user,
        # the checks below cannot run.
        if db is None or not auth_org_id or not auth_user_id:
            logger.error(
                f"Refusing to register project {project_id}: cannot authorize "
                f"(db={db is not None}, org={bool(auth_org_id)}, user={bool(auth_user_id)})"
            )
            raise RegistrationRejected(PROJECT_DENIED_REASON)

        from uuid import UUID

        from rhesis.backend.app.auth.org_project_access import has_org_wide_project_access
        from rhesis.backend.app.models.project import Project
        from rhesis.backend.app.models.project_membership import ProjectMembership

        try:
            project_uuid = UUID(project_id)
            auth_user_uuid = UUID(auth_user_id)
            auth_org_uuid = UUID(auth_org_id)
        except ValueError as exc:
            logger.error(f"Invalid UUID format in register: {exc}")
            raise RegistrationRejected(PROJECT_DENIED_REASON)

        project = db.query(Project).filter_by(id=project_uuid).first()
        if project is None:
            logger.error(f"Project {project_id} not found (org {auth_org_id})")
            raise RegistrationRejected(PROJECT_DENIED_REASON)

        if not has_org_wide_project_access(db, auth_user_uuid, auth_org_uuid, acting=True):
            membership = (
                db.query(ProjectMembership)
                .filter_by(
                    project_id=project_uuid,
                    user_id=auth_user_uuid,
                    organization_id=auth_org_uuid,
                )
                .first()
            )
            if not membership:
                logger.error(
                    f"Project {project_id} access denied: user {auth_user_id} "
                    f"is not a member (org {auth_org_id})"
                )
                raise RegistrationRejected(PROJECT_DENIED_REASON)

        if not _may_register(context, project_uuid, db):
            logger.error(
                f"Project {project_id} access denied: user {auth_user_id} lacks "
                f"{REGISTER_PERMISSION} (org {auth_org_id})"
            )
            raise RegistrationRejected(PROJECT_DENIED_REASON)

        logger.info(
            f"Project authorized: {project.name} ({project_id}) for connection {connection_id}"
        )

    async def _listen_for_rpc_requests(self) -> None:
        """
        Background task to handle RPC requests from workers.

        Listens on worker-specific channel for direct routing.
        Uses tenacity for exponential backoff and retry limits to prevent infinite crash loops.
        """
        if not redis_manager.is_available:
            logger.warning("⚠️ Redis not available, RPC listener not started")
            return

        worker_channel = f"ws:rpc:{self.worker_id}"
        logger.info(
            f"🎧 RPC LISTENER STARTED - Listening on '{worker_channel}' channel "
            f"for direct-routed SDK invocations"
        )

        try:
            # Use tenacity for retry logic with exponential backoff
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(10),
                wait=wait_exponential(multiplier=5, min=5, max=300),
                retry=retry_if_exception_type(Exception),
                reraise=False,
            ):
                with attempt:
                    try:
                        error_backoff = 0.0
                        while True:
                            try:
                                # Use BLPOP to wait for messages on worker-specific queue
                                # timeout=1 means check every second (allows for graceful shutdown)
                                result = await redis_manager.client.blpop(worker_channel, timeout=1)
                                error_backoff = 0.0

                                if result:
                                    # result is a tuple: (channel, message)
                                    _, message = result
                                    try:
                                        request = json.loads(message)
                                        await self._handle_rpc_request(request)
                                    except Exception as e:
                                        logger.error(
                                            f"Error handling RPC request: {e}", exc_info=True
                                        )
                            except asyncio.CancelledError:
                                logger.info("RPC listener cancelled, shutting down")
                                raise
                            except Exception as e:
                                logger.error(f"Error in RPC listener loop: {e}", exc_info=True)
                                # A dead Redis connection fails blpop instantly, so without a
                                # pause this spins and writes gigabytes of identical tracebacks.
                                error_backoff = min(max(error_backoff * 2, 1.0), 30.0)
                                await asyncio.sleep(error_backoff)

                    except asyncio.CancelledError:
                        raise  # Re-raise cancellation
                    except Exception as e:
                        attempt_num = attempt.retry_state.attempt_number
                        logger.error(
                            f"RPC listener crashed (attempt {attempt_num}/10): {e}",
                            exc_info=True,
                        )
                        if attempt_num < 10:
                            logger.warning("RPC listener will retry with exponential backoff...")
                        raise

            # If we exit the retry loop, we've exhausted all attempts
            logger.error(
                "RPC listener failed 10 times. Giving up on automatic restarts. "
                "Manual intervention required."
            )

        finally:
            logger.debug("RPC listener shutdown complete")

    async def _publish_error_response(self, request_id: str, key: str, details: str) -> None:
        """
        Publish error response to RPC client.

        Args:
            request_id: RPC request ID
            key: Connection key
            details: Error details
        """
        if not redis_manager.is_available:
            logger.error("Cannot publish error - Redis manager not available")
            return

        try:
            error_response = {
                "error": "send_failed",
                "details": details,
            }
            response_channel = f"ws:rpc:response:{request_id}"
            await redis_manager.client.publish(response_channel, json.dumps(error_response))
            logger.debug(f"Published error response for {request_id}")
        except Exception as e:
            logger.error(f"Failed to publish error response: {e}")

    async def _handle_rpc_request(self, request: Dict[str, Any]) -> None:
        """Handle RPC request from a Celery worker.

        Supports two dispatch modes:
        - **project:env** — test execution and project-scoped metrics
        - **connection_id** — connection-scoped metrics (no project needed)

        The dispatch mode is determined by the presence of ``connection_id``
        in the request payload.
        """
        request_id = request.get("request_id")
        request_type = request.get("request_type", "execute_test")
        if request_type == "deliver_result":
            self._accept_delivered_result(request)
            return
        inputs = request.get("inputs", {})
        name = request.get("function_name") or request.get("metric_name", "")
        logger.debug(f"RPC request received: {request_id} - {name} (type={request_type})")

        # Connection-scoped dispatch (metrics by connection_id)
        conn_id = request.get("connection_id")
        if conn_id:
            websocket = self._connections.get(conn_id)
            if not websocket:
                logger.error(f"Connection {conn_id} not found for RPC {request_id}")
                await self._publish_error_response(
                    request_id,
                    conn_id,
                    f"Connection {conn_id} not found",
                )
                return
            self._register_call(
                METRIC, request_id, conn_id, request.get("timeout"), metric_name=name
            )
            await self._forward_metric_to_sdk(request_id, conn_id, websocket, name, inputs)
            return

        # Project-scoped dispatch to the local connection serving the name
        project_id = request.get("project_id")
        environment = request.get("environment")
        key = self.get_connection_key(project_id, environment)
        if request_type == EXECUTE_PROBE:
            await self._forward_probe_to_sdk(request, key)
            return
        is_metric = request_type == EXECUTE_METRIC
        route = name_route(key, RouteKind.METRIC if is_metric else RouteKind.FUNCTION, name)
        routed_conn_id = self._serving_connection(route)

        if not routed_conn_id:
            logger.error(f"Worker routing mismatch: RPC for {name} in {key} but no connection.")
            await self._publish_error_response(
                request_id, key, f"Worker routing mismatch for {name} in {key}"
            )
            return

        websocket = self._connections[routed_conn_id]

        if is_metric:
            self._register_call(
                METRIC,
                request_id,
                routed_conn_id,
                request.get("timeout"),
                project_key=key,
                metric_name=name,
                route=route,
            )
            await self._forward_metric_to_sdk(request_id, routed_conn_id, websocket, name, inputs)
        else:
            # Bind before forwarding so the result validator can check the
            # connection even if the reply arrives before _forward_to_sdk returns.
            self._register_call(
                TEST,
                request_id,
                routed_conn_id,
                request.get("timeout"),
                project_key=key,
                route=route,
            )
            extras = _extract_execute_test_message_extras(request)
            await self._forward_to_sdk(
                request_id, routed_conn_id, websocket, name, inputs, execute_extras=extras
            )

    async def _forward_to_sdk(
        self,
        request_id: str,
        connection_id: str,
        websocket: WebSocket,
        function_name: str,
        inputs: Dict[str, Any],
        execute_extras: Dict[str, Any] | None = None,
    ) -> None:
        """Forward test RPC request to SDK via WebSocket."""
        message = ExecuteTestMessage(
            test_run_id=request_id,
            function_name=function_name,
            inputs=inputs,
            **(execute_extras or {}),
        )
        await self._forward_message_to_sdk(
            request_id=request_id,
            connection_id=connection_id,
            websocket=websocket,
            message=message,
            call_name=function_name,
            is_metric=False,
        )

    async def _forward_metric_to_sdk(
        self,
        request_id: str,
        connection_id: str,
        websocket: WebSocket,
        metric_name: str,
        inputs: Dict[str, Any],
    ) -> None:
        """Forward metric RPC request to SDK via WebSocket."""
        message = ExecuteMetricMessage(
            metric_run_id=request_id,
            metric_name=metric_name,
            inputs=inputs,
        )
        await self._forward_message_to_sdk(
            request_id=request_id,
            connection_id=connection_id,
            websocket=websocket,
            message=message,
            call_name=metric_name,
            is_metric=True,
        )

    async def _forward_probe_to_sdk(self, request: Dict[str, Any], key: str) -> None:
        """Forward a probe read to the connection serving the probe in project:env."""
        request_id = request.get("request_id")
        name = request.get("probe_name", "")
        route = name_route(key, RouteKind.PROBE, name)
        conn_id = self._serving_connection(route)
        if not conn_id:
            await self._publish_error_response(
                request_id, key, f"No connection serves probe {name}"
            )
            return
        self._register_call(
            PROBE, request_id, conn_id, request.get("timeout"), project_key=key, route=route
        )
        message = ExecuteProbeMessage(
            probe_run_id=request_id,
            probe_name=name,
            phase=request.get("phase", ""),
            context=request.get("context") or {},
        )
        try:
            await self._connections[conn_id].send_json(message.model_dump())
        except Exception as e:
            self._release_pending(PROBE, request_id)
            logger.error(f"Error forwarding probe request {request_id}: {e}")
            await self._drop_stale_connection(conn_id)
            await self._publish_error_response(request_id, conn_id, f"Failed to forward probe: {e}")

    async def _forward_message_to_sdk(
        self,
        request_id: str,
        connection_id: str,
        websocket: WebSocket,
        message: BaseModel,
        call_name: str,
        is_metric: bool,
    ) -> None:
        """Forward an RPC message to SDK with shared error handling."""
        request_prefix = "metric " if is_metric else ""
        failure_details = (
            "Failed to forward metric to WebSocket"
            if is_metric
            else "Failed to forward to WebSocket"
        )

        try:
            logger.info(f"Forwarding {request_prefix}RPC request {request_id} ({call_name}) to SDK")
            await websocket.send_json(message.model_dump())
        except Exception as e:
            self._release_pending(METRIC if is_metric else TEST, request_id)
            logger.error(f"Error forwarding {request_prefix}RPC request {request_id}: {e}")
            await self._drop_stale_connection(connection_id)
            await self._publish_error_response(
                request_id,
                connection_id,
                f"{failure_details}: {e}",
            )

    async def _drop_stale_connection(self, connection_id: str) -> None:
        """Treat a connection whose send failed as gone.

        Its routes fall to the next connection serving them, and its heartbeat stops
        refreshing its connection and org metric keys. Its socket's own teardown
        finds nothing left to clean.
        """
        logger.warning(f"Dropping connection {connection_id} after a failed send")
        self.disconnect_by_connection_id(connection_id)


# Global connection manager instance
connection_manager = ConnectionManager()
