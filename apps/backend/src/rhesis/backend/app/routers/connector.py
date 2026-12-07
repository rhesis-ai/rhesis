"""Connector router for bidirectional communication with SDKs."""

import asyncio
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from functools import partial
from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.principal import AuthKind, Principal
from rhesis.backend.app.auth.user_utils import authenticate_websocket, require_current_user_or_token
from rhesis.backend.app.crud import execution_trace as execution_trace_crud
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.dependencies import (
    per_user_rate_limit,
)
from rhesis.backend.app.error_handlers import PublicHTTPException
from rhesis.backend.app.models.enums import EndpointEnvironment
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.connector import (
    ConnectionStatusResponse,
    ExecutionTrace,
    TraceResponse,
    TriggerTestRequest,
    TriggerTestResponse,
)
from rhesis.backend.app.services.connector.manager import (
    NO_PROJECT_REASON,
    RegistrationRejected,
    connection_manager,
)
from rhesis.backend.app.services.connector.schemas import (
    CONNECTED_MIN_SDK_VERSION,
    WebSocketConnectionContext,
)
from rhesis.backend.app.services.connector.sdk_version import MIN_CONNECTOR_SDK_VERSION
from rhesis.backend.app.services.websocket.credential_liveness import credential_from_bearer
from rhesis.backend.app.services.websocket.membership import watch_membership
from rhesis.backend.app.utils.rate_limit import PROBE_RATE_LIMIT

logger = logging.getLogger(__name__)

router = RhesisRouter(prefix="/connector", tags=["connector"], resource="connector")


def _assert_project_membership(db: Session, project_id_str: str, user: User) -> None:
    """Raise 400 or 403 if *user* has no access to the project.

    Mirrors the membership check in ``get_project_context`` (dependencies.py)
    so that connector endpoints enforce the same project-isolation guarantee as
    the rest of the API.  Org owners bypass the membership requirement.
    """
    from rhesis.backend.app.auth.org_project_access import has_org_wide_project_access

    try:
        project_uuid = uuid.UUID(project_id_str)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid project_id: must be a UUID")

    project = db.query(Project).filter_by(id=project_uuid).first()
    if project is None:
        raise HTTPException(
            status_code=403,
            detail=f"User is not a member of project {project_id_str}",
        )

    # acting: these routes write with no capability check, so read-only roles are out.
    if has_org_wide_project_access(db, user.id, user.organization_id, acting=True):
        return

    membership = (
        db.query(ProjectMembership)
        .filter_by(
            project_id=project_uuid,
            user_id=user.id,
            organization_id=user.organization_id,
        )
        .first()
    )
    if not membership:
        raise HTTPException(
            status_code=403,
            detail=f"User is not a member of project {project_id_str}",
        )


# --- Security limits (configurable via env) ---
MAX_MESSAGE_SIZE = int(os.getenv("WS_MAX_MESSAGE_SIZE", str(1024 * 1024)))
IDLE_TIMEOUT = int(os.getenv("WS_IDLE_TIMEOUT", "300"))
# Protocol-level pings never reach receive_text(), so a quiet connector would hit
# IDLE_TIMEOUT and reconnect mid-call. SDKs answer this app-level ping with a pong,
# which resets the idle timer; a client that stops answering is still closed.
PING_INTERVAL = IDLE_TIMEOUT / 3
# Useful concurrency on one connection is roughly limit x call latency, so the
# old default of 50 capped a single endpoint at ~100 in-flight 2s calls, well
# below what one pod can absorb. Over the limit the frame is dropped and the
# caller sees only a 120s timeout, so setting this too low is paid for in
# mystery stalls rather than in backpressure.
RATE_LIMIT_PER_SECOND = int(os.getenv("WS_RATE_LIMIT", "500"))


async def require_websocket_user(websocket: WebSocket) -> tuple[User, Principal]:
    """FastAPI dependency that authenticates a WebSocket connection.

    Extracts the Bearer token, validates it, and returns the authenticated
    User with their Principal (the token's scopes and project, if any).
    Closes the WebSocket with code 1008 if authentication fails.
    """
    try:
        return await authenticate_websocket(websocket)
    except HTTPException as e:
        await websocket.close(code=1008, reason=str(e.detail))
        raise


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    auth: tuple[User, Principal] = Depends(require_websocket_user),
):
    """WebSocket endpoint for SDK connections.

    The connection belongs to the project of the API key it authenticates
    with. A key without a project is closed with 1008 right away; the
    ``register`` message then binds that project and an environment.
    """
    user, principal = auth
    token_project_id = principal.token_project_id
    context = WebSocketConnectionContext(
        user_id=str(user.id),
        organization_id=str(user.organization_id),
        token_project_id=str(token_project_id) if token_project_id else None,
        principal=principal,
    )
    logger.info(
        f"WebSocket authenticated: user={user.email}, connection_id={context.connection_id}"
    )

    await websocket.accept()

    # Accept first: a close before accept reaches the SDK as a bare 403, without the reason.
    if context.token_project_id is None:
        await websocket.close(code=1008, reason=NO_PROJECT_REASON)
        return

    def _drop_connection() -> None:
        connection_manager.disconnect_by_connection_id(context.connection_id)

    # Close the socket if the token/session it opened with is later revoked.
    bearer = websocket.headers.get("authorization", "").removeprefix("Bearer ").strip()
    credential = credential_from_bearer(bearer, context.user_id, principal.kind == AuthKind.SESSION)

    membership_watch = asyncio.create_task(
        watch_membership(
            websocket,
            context.user_id,
            context.organization_id,
            on_close=_drop_connection,
            credential=credential,
        )
    )

    keepalive = asyncio.create_task(_send_pings(websocket, context.connection_id))

    try:
        await connection_manager.connect(context.connection_id, context, websocket)

        await websocket.send_json(
            {
                "type": "connected",
                "status": "success",
                "connection_id": context.connection_id,
                "organization_id": context.organization_id,
                "user_id": context.user_id,
                "project_id": context.token_project_id,
                CONNECTED_MIN_SDK_VERSION: MIN_CONNECTOR_SDK_VERSION,
            }
        )

        await _message_loop(websocket, context)

    except WebSocketDisconnect:
        logger.info(f"WebSocket disconnected: {context.connection_id}")

    except Exception as e:
        logger.error(f"WebSocket error for {context.connection_id}: {e}")

    finally:
        membership_watch.cancel()
        keepalive.cancel()
        connection_manager.disconnect_by_connection_id(context.connection_id)
        # Let both finish unwinding before the endpoint returns.
        await asyncio.gather(membership_watch, keepalive, return_exceptions=True)


async def _send_pings(websocket: WebSocket, connection_id: str) -> None:
    """Send an app-level ping every ``PING_INTERVAL`` seconds until a send fails."""
    while True:
        await asyncio.sleep(PING_INTERVAL)
        try:
            await websocket.send_json({"type": "ping"})
        except Exception as e:
            logger.debug(f"Stopped pinging {connection_id}: {e}")
            return


async def _message_loop(
    websocket: WebSocket,
    context: WebSocketConnectionContext,
) -> None:
    """Listen for messages and dispatch to the connection manager.

    Security measures applied per-message:
    - **Size limit**: rejects payloads larger than ``MAX_MESSAGE_SIZE``.
    - **Idle timeout**: closes connection after ``IDLE_TIMEOUT`` seconds
      of inactivity.
    - **Rate limiting**: drops messages exceeding ``RATE_LIMIT_PER_SECOND``
      per sliding window.
    - **Malformed JSON**: sends an error back and continues.
    """
    msg_timestamps: list[float] = []

    def _open_db(project_id: str):
        """Open a tenant-scoped session, for the handlers that need one."""
        return get_db_with_tenant_variables(context.organization_id, context.user_id, project_id)

    while True:
        try:
            data = await asyncio.wait_for(
                websocket.receive_text(),
                timeout=IDLE_TIMEOUT,
            )
        except asyncio.TimeoutError:
            logger.warning(f"Idle timeout ({IDLE_TIMEOUT}s) for {context.connection_id}")
            await websocket.close(code=1000, reason="Idle timeout")
            return

        # --- Message size limit ---
        if len(data) > MAX_MESSAGE_SIZE:
            logger.warning(f"Oversized message ({len(data)} bytes) from {context.connection_id}")
            await websocket.send_json(
                {
                    "type": "error",
                    "detail": (f"Message too large (max {MAX_MESSAGE_SIZE} bytes)"),
                }
            )
            continue

        # --- Rate limiting (sliding window) ---
        now = time.monotonic()
        msg_timestamps = [t for t in msg_timestamps if now - t < 1.0]
        if len(msg_timestamps) >= RATE_LIMIT_PER_SECOND:
            logger.warning(f"Rate limit exceeded for {context.connection_id}")
            await websocket.send_json(
                {
                    "type": "error",
                    "detail": "Rate limit exceeded",
                }
            )
            continue
        msg_timestamps.append(now)

        # --- JSON parsing ---
        try:
            message: Dict[str, Any] = json.loads(data)
        except json.JSONDecodeError:
            await websocket.send_json(
                {
                    "type": "error",
                    "detail": "Invalid JSON",
                }
            )
            continue

        # Scope the session opened downstream to the connection's project. Without
        # it, auto_filter appends "WHERE project_id IS NULL" to every query, which
        # conflicts with the explicit project filters in the sync and result
        # handlers and returns zero rows.
        scope_project_id = context.token_project_id or ""

        try:
            response = await connection_manager.handle_message(
                connection_id=context.connection_id,
                message=message,
                db_factory=partial(_open_db, scope_project_id),
                organization_id=context.organization_id,
                user_id=context.user_id,
            )
        except RegistrationRejected as rejected:
            logger.warning(f"Registration rejected for {context.connection_id}: {rejected}")
            await websocket.close(code=1008, reason=str(rejected))
            return

        if response:
            await websocket.send_json(response)


@router.post(
    "/trigger",
    response_model=TriggerTestResponse,
    dependencies=[per_user_rate_limit(PROBE_RATE_LIMIT)],
)
async def trigger_test(
    request: TriggerTestRequest,
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Trigger a test execution via WebSocket.

    The caller must be authenticated and the project must belong to their
    organization.  This prevents unauthenticated or cross-tenant triggering.

    Args:
        request: Test trigger request
        current_user: Authenticated user (from Bearer token / API key)

    Returns:
        Test trigger response

    Raises:
        HTTPException: 400 if project_id is not a valid UUID
        HTTPException: 404 if project is not accessible or not connected
        HTTPException: 500 if sending the request to the SDK fails
    """
    organization_id = str(current_user.organization_id)
    user_id = str(current_user.id)

    # Validate project membership before touching the connection layer.
    with get_db_with_tenant_variables(organization_id, user_id, "") as db:
        _assert_project_membership(db, request.project_id, current_user)

    # Check for a LOCAL connection only — send_test_request() cannot route to
    # remote instances.  is_connected() is Redis-aware and would return True for
    # a project connected to a different backend pod, leading to a misleading 500.
    if not connection_manager.has_local_route(
        request.project_id, request.environment, request.function_name
    ):
        raise HTTPException(
            status_code=404,
            detail=f"Project {request.project_id} ({request.environment}) not connected",
        )

    # Generate test run ID
    test_run_id = f"test_{uuid.uuid4().hex[:12]}"

    # Send test request
    success = await connection_manager.send_test_request(
        project_id=request.project_id,
        environment=request.environment,
        test_run_id=test_run_id,
        function_name=request.function_name,
        inputs=request.inputs,
    )

    if not success:
        # Hand-written and free of internals: the caller's own connected SDK
        # client dropped the request, which is the one thing they can act on.
        raise PublicHTTPException(status_code=500, detail="Failed to send test request to SDK")

    return TriggerTestResponse(
        success=True,
        test_run_id=test_run_id,
        message=f"Test execution requested for {request.function_name}",
    )


@router.get("/status/{project_id}", response_model=ConnectionStatusResponse)
async def get_status(
    project_id: str,
    environment: Optional[EndpointEnvironment] = None,
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Get connection status for a project, across every backend replica.

    The caller must be authenticated and a member of the requested project.

    Args:
        project_id: Project identifier
        environment: Report only this environment; every environment when omitted
        current_user: Authenticated user (from Bearer token / API key)

    Returns:
        Connection status per environment
    """
    organization_id = str(current_user.organization_id)
    user_id = str(current_user.id)

    with get_db_with_tenant_variables(organization_id, user_id, "") as db:
        _assert_project_membership(db, project_id, current_user)

    environments = [environment] if environment else list(EndpointEnvironment)
    statuses = await connection_manager.environment_statuses(
        project_id, [env.value for env in environments]
    )
    return ConnectionStatusResponse(
        project_id=project_id,
        connected=any(s.connected for s in statuses),
        environments=statuses,
    )


@router.post("/trace", response_model=TraceResponse)
def receive_trace(
    trace: ExecutionTrace,
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Receive execution trace from SDK.

    This endpoint receives traces for all normal executions of
    decorated functions (observability). The caller must be authenticated
    and a member of the project the trace belongs to.

    Args:
        trace: Execution trace data
        current_user: Authenticated user (from Bearer token / API key)

    Returns:
        Success response
    """
    organization_id = str(current_user.organization_id)
    user_id = str(current_user.id)

    # Project scope (not org-level "") is required here: project_isolation is a
    # fail-closed RESTRICTIVE policy, so inserting this project-scoped row with
    # an empty project scope would be denied by RLS in production.
    with get_db_with_tenant_variables(organization_id, user_id, str(trace.project_id)) as db:
        _assert_project_membership(db, str(trace.project_id), current_user)

        record = execution_trace_crud.create_execution_trace(
            db,
            project_id=trace.project_id,
            organization_id=current_user.organization_id,
            environment=trace.environment,
            function_name=trace.function_name,
            inputs=trace.inputs,
            output=trace.output,
            duration_ms=trace.duration_ms,
            status=trace.status,
            error=trace.error,
            executed_at=datetime.fromtimestamp(trace.timestamp, tz=timezone.utc),
        )
        trace_id = str(record.id)

    logger.info("=" * 80)
    logger.info("📊 EXECUTION TRACE RECEIVED")
    logger.info(f"Project: {trace.project_id}:{trace.environment}")
    logger.info(f"Function: {trace.function_name}")
    logger.info(f"Status: {trace.status}")
    logger.info(f"Duration: {trace.duration_ms:.2f}ms")

    if trace.status == "success":
        if trace.output:
            output_str = str(trace.output)
            if len(output_str) > 200:
                logger.info(f"Output (truncated): {output_str[:200]}...")
            else:
                logger.info(f"Output: {output_str}")
    else:
        logger.error(f"Error: {trace.error}")

    logger.info("=" * 80)

    return TraceResponse(status="received", trace_id=trace_id)
