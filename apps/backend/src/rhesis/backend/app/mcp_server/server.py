"""MCP server creation, request dispatching, and FastAPI integration.

Creates the low-level ``MCPServer``, registers the tool-list and
call-tool handlers (single dispatcher), and mounts the server on
the FastAPI application via ``StreamableHTTPSessionManager``.
"""

import json
import logging
from typing import Any, Dict, FrozenSet, Optional

import anyio
import httpx
import mcp.types as mcp_types
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from mcp.server.lowlevel.server import Server as MCPServer
from mcp.server.lowlevel.server import request_ctx
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.token_utils import get_secret_key
from rhesis.backend.app.auth.user_utils import get_authenticated_user_with_context
from rhesis.backend.app.constants import DEV_SESSION_HEADER, WORK_HEADERS
from rhesis.backend.app.dependencies import get_project_context
from rhesis.backend.app.mcp_server.tools import (
    annotate_write_count,
    apply_query_overrides,
    build_tools_and_operations,
    format_list_response,
    format_unknown,
    request_body,
    take_path,
    take_query,
    unknown_arguments,
    visible_tools_for,
)
from rhesis.backend.app.mcp_server.validation import input_problem
from rhesis.backend.app.provenance import Channel, in_process_headers
from rhesis.backend.app.services.dev_session.context import current_group_id
from rhesis.backend.app.services.oauth_server import issuer_for, www_authenticate

logger = logging.getLogger(__name__)

_MCP_METHODS = ["GET", "POST", "DELETE"]


# ── Response formatters ────────────────────────────────────────────


def format_success(
    response: httpx.Response,
    page_size: Optional[int] = None,
    current_skip: int = 0,
    body: Optional[Dict[str, Any]] = None,
    op: Optional[Dict[str, Any]] = None,
) -> str:
    """Format a successful response as a JSON string for MCP.

    When ``page_size`` is provided (peek-ahead pagination), list responses
    are wrapped with ``_pagination`` metadata so the LLM always knows
    whether the result set is complete or truncated.

    When the tool declares a ``count_check``, a write that created fewer rows
    than it was sent says so in the response rather than leaving the agent to
    report the number it asked for.
    """
    try:
        data = response.json()
    except Exception:
        data = response.text

    if op is not None:
        data = annotate_write_count(data, body, op)

    return json.dumps(
        format_list_response(data, page_size, current_skip),
        default=str,
    )


def format_error(response: httpx.Response) -> str:
    """Format an error response as a JSON string for MCP."""
    try:
        detail = response.json()
    except Exception:
        detail = response.text
    error = {
        "error": True,
        "status_code": response.status_code,
        "detail": detail,
    }
    return json.dumps(error, default=str)


def format_unavailable(name: str) -> str:
    """Same answer for an unknown tool and one hidden from this caller."""
    return json.dumps(
        {
            "error": True,
            "detail": (
                f"Tool not available: {name}. It is not available on this plan or "
                "for this role, or it does not exist."
            ),
        }
    )


def _current_request() -> Optional[Request]:
    """The HTTP request that carried the current MCP message, if any."""
    try:
        return getattr(request_ctx.get(), "request", None)
    except LookupError:
        return None


def _forwarded_project_id(request: Request) -> str:
    """The project scope the call is forwarded with: header first, then the token's."""
    return request.headers.get("x-project-id", "") or getattr(
        request.state, "api_token_project_id", ""
    )


async def _work_headers(request: Request, project_value: str) -> Dict[str, str]:
    """Which work the call belongs to: the checkout context `rhesis mcp` sent, else the
    caller's current group (the hosted server has no checkout of its own to read)."""
    sent = {name: request.headers[name] for name in WORK_HEADERS if request.headers.get(name)}
    if sent or project_value:
        return sent
    user = getattr(request.state, "user", None)
    group_id = await current_group_id(str(user.id)) if user is not None else None
    return {DEV_SESSION_HEADER: group_id} if group_id else {}


def _visible_tool_names(request: Request, operation_map: Dict[str, dict]) -> FrozenSet[str]:
    """Tools the caller of *request* can use. Sync DB work; run it off the loop."""
    # Set by _MCPApp, which authenticates every request before it reaches here.
    user = getattr(request.state, "user", None)
    if user is None:
        return frozenset()
    forwarded = _forwarded_project_id(request)
    try:
        # The project the routes will see: a stale header-only hint drops to org scope.
        project_id = get_project_context(request, user, forwarded or None)
    except HTTPException as exc:
        # A token scoped to another project: every call would fail.
        logger.info("MCP tools hidden for user %s: %s", user.id, exc.detail)
        return frozenset()
    principal = resolve_principal_from_request(user, request)
    return visible_tools_for(operation_map, principal, project_id)


# ── MCP server factory ─────────────────────────────────────────────


def _create_mcp_server(fastapi_app: Any) -> MCPServer:
    """Create the low-level MCP Server with tool handlers."""
    tools, operation_map = build_tools_and_operations(fastapi_app)

    server = MCPServer(
        name="Rhesis",
        instructions=(
            "Rhesis platform API tools for AI test suite design and execution. "
            "Entity model: Project owns Endpoints; Requirements link to Metrics "
            "(add_requirement_to_metric) before generate_test_set; Sources ground "
            "single-turn generation; TestSet + Endpoint → execute_test_set → "
            "TestRun → TestResults. "
            "Creation order: requirements → metrics → requirement-metric mappings → "
            "generate_test_set → verify (get_test_set, list_test_set_tests) → "
            "execute_test_set → analyze (get_test_run, get_insights). "
            "Resolve entities by name via list_* + $filter; use get_* for full detail."
        ),
    )

    async def visible_for(request: Optional[Request]) -> FrozenSet[str]:
        # No HTTP request means no caller to check, and no auth to forward.
        if request is None:
            return frozenset()
        return await anyio.to_thread.run_sync(_visible_tool_names, request, operation_map)

    # MCP clients cache this list, so a plan or role change shows on the next session.
    # Returned as a ListToolsResult because the SDK then adds to its tool cache
    # instead of replacing it: that cache is shared by every caller and only
    # feeds input validation, so one caller's shorter list must not shrink it.
    @server.list_tools()
    async def handle_list_tools() -> mcp_types.ListToolsResult:
        visible = await visible_for(_current_request())
        return mcp_types.ListToolsResult(tools=[tool for tool in tools if tool.name in visible])

    input_schemas = {tool.name: tool.inputSchema for tool in tools}

    # Arguments are checked here, not by the library, so a refusal names the field.
    @server.call_tool(validate_input=False)
    async def handle_call_tool(name: str, arguments: dict) -> list[mcp_types.TextContent]:
        request = _current_request()
        op = operation_map.get(name)
        # A client holding an older list gets a clear answer rather than a raw 403 or 404.
        if request is None or op is None or name not in await visible_for(request):
            return [mcp_types.TextContent(type="text", text=format_unavailable(name))]
        problem = input_problem(arguments or {}, input_schemas.get(name) or {})
        if problem:
            # Raised so the library marks the result as an error, as its own check did.
            raise ValueError(problem)

        arguments = dict(arguments)  # copy to pop from

        # Auth and project scope come from the original HTTP request that
        # carried this MCP message.
        headers: Dict[str, str] = {}
        auth_value = request.headers.get("authorization", "")
        if auth_value:
            headers["Authorization"] = auth_value
        # Forward project scope so project-isolated resources (endpoints,
        # etc.) resolve under the correct RLS project. Without the token
        # fallback, MCP clients that authenticate with a project-scoped
        # token (e.g. Cursor) would see no project filtering on list endpoints.
        project_value = _forwarded_project_id(request)
        if project_value:
            headers["X-Project-Id"] = project_value
        headers.update(in_process_headers(Channel.MCP, request))
        headers.update(await _work_headers(request, project_value))

        path = take_path(arguments, op)
        query = take_query(arguments, op)
        unknown = unknown_arguments(arguments, op)
        if unknown:
            return [mcp_types.TextContent(type="text", text=format_unknown(name, unknown, op))]

        # Apply default_query and page_size peek-ahead. Both are declared in
        # mcp_tools.yaml and enforced here regardless of what the agent passed.
        query, current_skip, page_size = apply_query_overrides(query, op)

        # 3. Remaining arguments = request body
        body = request_body(arguments, op)

        # 4. Proxy via httpx ASGITransport (in-process)
        transport = httpx.ASGITransport(app=fastapi_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://mcp-internal") as client:
            response = await client.request(
                method=op["method"],
                url=path,
                headers=headers,
                params=query,
                json=body,
            )

        if response.status_code >= 400:
            text = format_error(response)
        else:
            text = format_success(
                response,
                page_size=page_size,
                current_skip=current_skip,
                body=body,
                op=op,
            )

        return [mcp_types.TextContent(type="text", text=text)]

    logger.info("MCP server initialized with %d tools", len(tools))
    return server


# ── FastAPI integration ────────────────────────────────────────────


def setup_mcp_server(
    fastapi_app: Any,
) -> StreamableHTTPSessionManager:
    """Create MCP server and mount it on the FastAPI application.

    Returns the ``StreamableHTTPSessionManager`` so the caller can
    start it in the application lifespan (``async with sm.run()``).
    FastAPI's ``Mount`` does not propagate lifespan events to
    sub-applications, so the session manager must be started by
    the parent app.
    """
    mcp_server = _create_mcp_server(fastapi_app)

    session_manager = StreamableHTTPSessionManager(
        app=mcp_server,
        stateless=True,
        security_settings=TransportSecuritySettings(
            # DNS rebinding protection is unnecessary here: the MCP
            # server is mounted in-process via ASGI transport (no
            # actual network hop), so Host header validation adds no
            # security value and would break internal httpx calls.
            enable_dns_rebinding_protection=False,
        ),
    )

    # ASGI wrapper that validates auth before delegating to the
    # session manager.  MCP uses raw ASGI (not FastAPI routes), so
    # AuthenticatedAPIRoute doesn't apply — we check the bearer
    # token ourselves.
    class _MCPApp:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] == "http":
                request = Request(scope, receive, send)
                auth_header = request.headers.get("authorization", "")
                credentials: Optional[HTTPAuthorizationCredentials] = None
                if auth_header.lower().startswith("bearer "):
                    credentials = HTTPAuthorizationCredentials(
                        scheme="Bearer",
                        credentials=auth_header[7:],
                    )

                try:
                    secret_key = get_secret_key()
                except Exception:
                    # Secret key misconfiguration — log loudly so ops can detect it.
                    # Treat as unauthenticated rather than crashing the ASGI app.
                    logger.error("MCP auth: JWT secret key is not configured or unavailable")
                    secret_key = None

                user = await get_authenticated_user_with_context(
                    request,
                    credentials=credentials,
                    secret_key=secret_key,
                )
                if user is None:
                    # The challenge is what lets an MCP client find browser sign-in.
                    challenge = www_authenticate(issuer_for(request.url.scheme, request.url.netloc))
                    response = JSONResponse(
                        status_code=401,
                        content={"detail": "Authentication required"},
                        headers={"WWW-Authenticate": challenge} if challenge else None,
                    )
                    await response(scope, receive, send)
                    return

            # Read the session manager from app state so the lifespan
            # can swap in a fresh instance on each startup.
            sm = fastapi_app.state.mcp_session_manager
            await sm.handle_request(scope, receive, send)

    mcp_app = _MCPApp()
    # The bare path too: a Mount alone answers /mcp with a 307, which some clients
    # don't follow for POST, and /mcp is the resource URL sign-in advertises.
    fastapi_app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=_MCP_METHODS))
    fastapi_app.mount("/mcp", mcp_app)

    # Store the MCP server so the lifespan can create a fresh session
    # manager on each startup (StreamableHTTPSessionManager.run() can
    # only be called once per instance).
    fastapi_app.state.mcp_server = mcp_server
    fastapi_app.state.mcp_session_manager = session_manager

    logger.info("MCP endpoint mounted at /mcp")
    return session_manager
