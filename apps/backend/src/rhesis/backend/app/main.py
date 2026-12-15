"""
Main module for the FastAPI application.

This module creates the FastAPI application and includes all the routers
defined in the `routers` module. It also creates the database tables
using the `Base` object from the `database` module.

"""

import asyncio
import logging
import os
import time
from contextlib import AsyncExitStack, asynccontextmanager

# Initialize OpenTelemetry FIRST, before any OpenTelemetry imports
from rhesis.backend.telemetry import initialize_telemetry

initialize_telemetry()

# ruff: noqa: E402 - Imports must come after telemetry initialization
import anyio
from fastapi import Depends, FastAPI, Request
from fastapi import HTTPException as FastAPIHTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from rhesis.backend import __version__
from rhesis.backend.app.auth.public_routes import PUBLIC_ROUTES
from rhesis.backend.app.auth.url_utils import OAUTH_COOKIE_MAX_AGE_SECONDS, OAUTH_COOKIE_NAME
from rhesis.backend.app.auth.user_utils import (
    require_current_user,
    require_current_user_or_token,
    require_current_user_or_token_without_context,
)
from rhesis.backend.app.config.settings import (
    get_application_settings,
    get_auth_settings,
    get_frontend_settings,
    get_trace_ingest_settings,
)
from rhesis.backend.app.database import (
    Base,
    assert_runtime_role_restricted,
    engine,
    get_db,
    runtime_role_check_required,
)
from rhesis.backend.app.error_handlers import (
    create_validation_error_response,
    http_exception_handler,
    log_validation_error,
    unhandled_exception_handler,
)
from rhesis.backend.app.middleware.otlp_error import OTLPErrorMiddleware
from rhesis.backend.app.provenance import ProvenanceMiddleware
from rhesis.backend.app.quota.enforcement import QuotaExceededError, quota_exceeded_response_body
from rhesis.backend.app.quota.hosted_spend import seconds_until_reset
from rhesis.backend.app.routers import routers
from rhesis.backend.app.routers.base import first_dependency_of
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.app.utils.database_exceptions import ItemDeletedException, ItemNotFoundException
from rhesis.backend.app.utils.foreign_refs import ForeignReferenceError
from rhesis.backend.app.utils.git_utils import get_version_info
from rhesis.backend.app.utils.request_context import RequestIDMiddleware
from rhesis.backend.local_init import initialize_local_environment
from rhesis.backend.logging import set_logger
from rhesis.backend.telemetry.middleware import TelemetryMiddleware
from rhesis.sdk.models.base import ModelCallRefused

logger = logging.getLogger(__name__)

Base.metadata.create_all(bind=engine)

# PUBLIC_ROUTES lives in rhesis.backend.app.auth.public_routes so EE can
# extend it from its bootstrap (e.g. to register its own public callback
# paths) before `app.include_router` runs for the EE routers.


def _inject_route_dependency(route: APIRoute, dependency) -> None:
    """Insert *dependency* as the first dependency on an already-registered route.

    Shared by :func:`apply_auth_backstop` (authentication) and
    :func:`apply_authz_backstop` (authorization).  Both rewrite a route's
    resolved ``dependant`` *after* registration rather than at decoration time:
    ``include_router`` copies each route with its own ``route_class``, so
    ``FastAPI(route_class=...)`` does not propagate to copied routes.  Rewriting
    the dependant post-hoc is the reliable way to cover every route, including
    those added by EE.

    ``get_parameterless_sub_dependant`` is what FastAPI uses internally for
    ``dependencies=[...]`` entries; inserting at index 0 makes the backstop run
    before the handler's own dependencies.
    """
    from fastapi.dependencies.utils import get_parameterless_sub_dependant

    sub_dependant = get_parameterless_sub_dependant(depends=dependency, path=route.path_format)
    route.dependant.dependencies.insert(0, sub_dependant)
    route.dependencies.insert(0, dependency)


def apply_first_dependencies(app: FastAPI) -> None:
    """Insert each marked endpoint's first dependency at the head of its route."""
    for route in app.routes:
        dependency = first_dependency_of(getattr(route, "endpoint", None))
        if isinstance(route, APIRoute) and dependency is not None:
            _inject_route_dependency(route, Depends(dependency))


def apply_authz_backstop(app: FastAPI) -> None:
    """Inject a permission check on every non-exempt HTTP route.

    Mirrors :func:`apply_auth_backstop` exactly, but for *authorization* rather
    than authentication.  Called **after** :func:`apply_auth_backstop` and
    :func:`~rhesis.backend.app.auth.capabilities.register_capabilities` so all
    routes (core + EE) are registered and the capability map is warm.

    For each :class:`~fastapi.routing.APIRoute` (steps 1-3 are
    :func:`~rhesis.backend.app.auth.rbac.enforced_capability_for_route`, which the
    MCP tool list also uses):

    1. Skip routes in :data:`~rhesis.backend.app.auth.public_routes.PUBLIC_ROUTES`
       — no auth, so no authz either.
    2. Skip routes in
       :data:`~rhesis.backend.app.auth.public_routes.AUTHZ_EXEMPT_ROUTES`
       — authenticated but deliberately exempt (onboarding, bootstrap).
    3. Resolve the route's capability via
       :func:`~rhesis.backend.app.auth.capabilities.get_capability_for_route`.
       If ``None`` (unmapped or in the deriver skip-list), leave the route
       unchanged — the CI drift guard (:mod:`tests.backend.security.test_authz_coverage`)
       will flag these as failures.
    4. Inject one parameterless ``require_permission(capability)`` sub-dependant
       using the same mechanism as :func:`apply_auth_backstop`
       (``get_parameterless_sub_dependant`` + ``route.dependant.dependencies.insert``).
       Because FastAPI deduplicates dependency results per request, the extra
       ``require_current_user_or_token`` call inside ``require_permission``
       resolves only once even when the handler also declares it.

    WebSocket routes (``APIWebSocketRoute``) and mounts are skipped; they
    authenticate and authorise manually in their handlers.
    """
    from rhesis.backend.app.auth.rbac import enforced_capability_for_route, require_permission

    for route in app.router.routes:
        if not isinstance(route, APIRoute):
            continue
        cap = enforced_capability_for_route(route)
        if cap is None:
            # Public, exempt or unmapped; the drift guard in test_authz_coverage.py flags unmapped.
            continue
        _inject_route_dependency(route, Depends(require_permission(cap)))


# Authentication dependencies the backstop recognizes as "already protected".
#
# A route that declares any of these — directly or transitively via a tenant
# dependency such as ``get_tenant_db_session`` (which itself depends on
# ``require_current_user_or_token``) — is already authenticated. The backstop
# must NOT inject ``require_current_user_or_token`` on top of these, because
# some routes intentionally use a *weaker* policy: onboarding routes
# (``POST /organizations/``, ``PUT /users/{id}``) use
# ``require_current_user_or_token_without_context`` so a brand-new user who has
# no organization yet can create one. Blindly stacking the org-requiring
# variant on top breaks onboarding with a 403 ("User is not associated with an
# organization").
_AUTH_DEPENDENCY_CALLS = frozenset(
    {
        require_current_user_or_token,
        require_current_user_or_token_without_context,
        require_current_user,
    }
)


def _dependant_has_auth(dependant, seen: set | None = None) -> bool:
    """Recursively check whether a route's dependant tree declares any auth dependency.

    Walks the sub-dependency graph so transitive auth (e.g. a route depending on
    ``get_tenant_db_session`` -> ``get_tenant_context`` -> ``require_current_user_or_token``)
    is detected, not just auth declared directly on the handler.
    """
    if seen is None:
        seen = set()
    for sub in dependant.dependencies:
        call = getattr(sub, "call", None)
        if call in _AUTH_DEPENDENCY_CALLS:
            return True
        if call is not None and id(call) not in seen:
            seen.add(id(call))
            if _dependant_has_auth(sub, seen):
                return True
    return False


def apply_auth_backstop(app: FastAPI) -> None:
    """Append a baseline auth dependency to routes that declare none.

    Defense-in-depth backstop: every HTTP route whose exact path is **not** in
    :data:`PUBLIC_ROUTES` and that does **not** already declare an
    authentication dependency gets ``require_current_user_or_token`` injected,
    guaranteeing that no route is ever accidentally exposed without
    authentication.

    Routes that already declare an auth dependency are left untouched so their
    own (possibly weaker) policy remains authoritative. This matters for
    onboarding: ``POST /organizations/`` and ``PUT /users/{id}`` use
    ``require_current_user_or_token_without_context`` so a brand-new user with
    no organization can create one. Stacking the org-requiring
    ``require_current_user_or_token`` on top of those would reject onboarding
    with a 403 even though the route is correctly authenticated.

    Post-hoc injection (see :func:`_inject_route_dependency`) is used rather than
    a custom ``route_class`` because ``include_router`` copies routes with their
    own class and ``FastAPI(route_class=...)`` does not propagate.

    WebSocket routes (``APIWebSocketRoute``) and mounts are skipped; they
    authenticate manually in their handlers.

    Must be called **after** all routers (core + EE) and app-level routes are
    registered.
    """
    backstop = Depends(require_current_user_or_token)
    for route in app.router.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path in PUBLIC_ROUTES:
            continue
        # Skip routes that already authenticate themselves (directly or via a
        # tenant dependency). Injecting on top would override an intentionally
        # weaker policy such as the context-free auth used during onboarding.
        if _dependant_has_auth(route.dependant):
            continue
        _inject_route_dependency(route, backstop)


def _response_carries_affordances(response_model) -> bool:
    """True if *response_model* is, contains, or wraps a ``WithPermittedActions`` schema.

    Unwraps typing generics (``List[X]``, ``Optional[X]``, ``Union[...]``) so list
    and optional response models are detected, not just bare model classes. Warns
    if a matching schema left ``__resource_type__`` unset, since that silently
    yields empty ``permitted_actions`` for every response using it.
    """
    from typing import get_args

    from rhesis.backend.app.schemas.affordances import WithPermittedActions

    seen: set = set()
    found = False
    stack = [response_model]
    while stack:
        tp = stack.pop()
        if tp is None or id(tp) in seen:
            continue
        seen.add(id(tp))
        args = get_args(tp)
        if args:
            stack.extend(args)
            continue
        try:
            if isinstance(tp, type) and issubclass(tp, WithPermittedActions):
                found = True
                if tp.__resource_type__ is None:
                    logger.warning(
                        "%s mixes in WithPermittedActions but has no __resource_type__ "
                        "set; permitted_actions will always be empty for this schema",
                        tp.__name__,
                    )
        except TypeError:
            continue
    return found


def apply_affordance_backstop(app: FastAPI) -> None:
    """Inject the affordance-context binder on every route that returns affordances.

    Object-level ``permitted_actions`` are filled automatically during response
    serialization by the
    :class:`~rhesis.backend.app.schemas.affordances.WithPermittedActions` validator,
    which reads a per-request ContextVar bound by
    :func:`~rhesis.backend.app.dependencies.bind_affordance_context`. Rather than
    have every router remember to add that dependency — and silently ship empty
    affordances if it forgets — inject it here for exactly the routes whose
    ``response_model`` carries the mixin, detected via
    :func:`_response_carries_affordances`.

    Routes whose response does not carry the mixin are left untouched, so
    onboarding/context-free routes are never forced through the tenant-db + auth
    dependencies the binder pulls in. ``PUBLIC_ROUTES`` are skipped outright.

    Must run **after** all routers (core + EE) are registered, like the auth/authz
    backstops, so every affordance-bearing route is covered.
    """
    from rhesis.backend.app.dependencies import bind_affordance_context

    dep = Depends(bind_affordance_context)
    for route in app.router.routes:
        if not isinstance(route, APIRoute):
            continue
        if route.path in PUBLIC_ROUTES:
            continue
        if not _response_carries_affordances(route.response_model):
            continue
        _inject_route_dependency(route, dep)


def get_api_description():
    """Generate API description with version information."""
    version_info = get_version_info()

    description = "API for testing and evaluating AI models.\n\n## Version Information\n"

    # Add version details
    description += f"- **Version**: {version_info['version']}\n"
    if "branch" in version_info:
        description += f"- **Branch**: {version_info['branch']}\n"
    if "commit" in version_info:
        description += f"- **Commit**: {version_info['commit']}\n"

    description += """
## URL Encoding
When using curl, special characters in URLs need to be URL-encoded. For example:
- Encoded: `/tests/?%24filter=prompt_id%20eq%20'89905869-e8e9-4b2f-b362-3598cfe91968'`
- Unencoded: `/tests/?$filter=prompt_id eq '89905869-e8e9-4b2f-b362-3598cfe91968'`

The `$` character must be encoded as `%24` when using curl.
Web browsers handle this automatically.
"""

    return description


def _validate_test_identity_override(db) -> None:
    """Fail startup loudly if RHESIS_TEST_ORGANIZATION_ID/RHESIS_TEST_USER_ID
    are set but don't resolve to a local organization/user.

    See ``app/utils/observability.py:_build_test_identity_override`` for why
    this override exists. Without this check, a typo'd id would surface as
    an opaque FK/RLS error deep inside the first connector-invoked endpoint
    call instead of at startup.
    """
    organization_id = os.getenv("RHESIS_TEST_ORGANIZATION_ID") or None
    user_id = os.getenv("RHESIS_TEST_USER_ID") or None
    if not organization_id or not user_id:
        return

    from rhesis.backend.app import models

    if not db.query(models.Organization).filter(models.Organization.id == organization_id).first():
        raise RuntimeError(
            f"RHESIS_TEST_ORGANIZATION_ID={organization_id} does not match any local organization."
        )
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise RuntimeError(f"RHESIS_TEST_USER_ID={user_id} does not match any local user.")
    if str(user.organization_id) != organization_id:
        raise RuntimeError(
            f"RHESIS_TEST_USER_ID={user_id} belongs to organization {user.organization_id}, "
            f"not RHESIS_TEST_ORGANIZATION_ID={organization_id}."
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Lifespan context manager for FastAPI application.

    Handles startup and shutdown events using the modern lifespan approach.
    Replaces the deprecated @app.on_event("startup") and @app.on_event("shutdown").
    """
    set_logger()

    _quotas = get_application_settings().usage_quotas_enabled
    logger.info("Usage quota enforcement: %s", "enabled" if _quotas else "disabled (self-hosted)")

    # Apply fail-fast Celery broker settings for the web process.
    # Must happen before any Celery task is published from an HTTP handler.
    from rhesis.backend.celery.core import apply_web_context_overrides

    apply_web_context_overrides()

    # Register the process-wide token-usage sink before anything can build a
    # model, so no LLM call in this process goes unaccounted.
    from rhesis.backend.app.utils.usage_tracking import install_usage_sink

    install_usage_sink()

    # Set anyio threadpool size for async-to-thread offloading.
    # Default is 40; 100 is a reasonable production value for 2 vCPU + concurrency 80.
    try:
        from anyio import to_thread

        await to_thread.run_sync(lambda: None)  # warm the thread limiter

        limiter = to_thread.current_default_thread_limiter()
        limiter.total_tokens = int(os.getenv("ANYIO_THREADPOOL_SIZE", "100"))
    except Exception as _tp_err:
        logger.warning(f"Could not configure anyio thread limiter: {_tp_err}")

    # Report a DEFAULT_*_MODEL this deployment cannot build, before anything
    # needs one. Nothing downstream depends on the result, so it goes first and
    # the rest of startup carries on regardless.
    from rhesis.backend.app.utils.user_model_utils import warn_on_unbuildable_default_models

    warn_on_unbuildable_default_models()

    # Email to members carries the operator's imprint only when they set one.
    from rhesis.backend.notifications.email.brand import warn_if_imprint_missing

    warn_if_imprint_missing()

    # Build the storage backend once so a broken STORAGE_SERVICE_URI stops startup
    # instead of failing the first upload.
    from rhesis.backend.app.services.storage_service import StorageService

    StorageService()

    # Startup: Initialize local environment + run any registered startup hooks.
    # Hooks must be idempotent; failures abort startup so misconfiguration is loud.
    # The RBAC catalog is now seeded by Alembic data migrations, not a startup hook,
    # so this block primarily handles quick-start/local seeding via
    # initialize_local_environment.
    #
    # Both calls share a single get_db() transaction deliberately: if either
    # fails the whole block rolls back atomically, avoiding a half-initialised
    # DB state.
    #
    # This block must complete and commit before the lifespan yield below so that
    # DB state is consistent before the first request is served.
    from rhesis.backend.app.startup_hooks import run_startup_hooks

    with get_db() as db:
        if runtime_role_check_required(get_application_settings()):
            assert_runtime_role_restricted(db)
        initialize_local_environment(db)
        run_startup_hooks(db)
        _validate_test_identity_override(db)

    # Pre-fetch exchange rate on startup (non-blocking async)
    from rhesis.backend.app.services.exchange_rate import get_usd_to_eur_rate_async

    try:
        rate = await get_usd_to_eur_rate_async()
        logger.info(f"💱 Exchange rate initialized: 1 USD = {rate:.4f} EUR")
    except Exception as e:
        logger.warning(f"Failed to initialize exchange rate on startup: {e}")

    # Initialize Redis for SDK RPC (optional, doesn't fail startup)
    from rhesis.backend.app.services.connector.manager import connection_manager
    from rhesis.backend.app.services.connector.redis_client import redis_manager

    await redis_manager.initialize()  # Logs warning if fails, doesn't raise

    # Only start RPC listener if Redis is available
    if redis_manager.is_available:
        connection_manager.start_rpc_listener()
        logger.info(
            "🚀 SDK RPC SYSTEM INITIALIZED - Workers can now invoke SDK functions via Redis bridge"
        )
    else:
        logger.warning(
            "⚠️ Redis not available - SDK RPC from workers will not work. "
            "Workers will not be able to invoke SDK functions."
        )

    # Initialize conversation linking cache (Redis with in-memory fallback)
    from rhesis.backend.app.services.telemetry.conversation_linking import (
        initialize_cache as init_conv_cache,
    )
    from rhesis.backend.app.services.telemetry.trace_metrics_cache import (
        initialize_cache as init_metrics_cache,
    )

    init_conv_cache()
    init_metrics_cache()

    # Initialize permission cache (Redis DB 5, in-memory fallback — SP5)
    from rhesis.backend.app.services.permission_cache import (
        initialize_cache as init_permission_cache,
    )

    init_permission_cache()

    # Initialize WebSocket Redis subscriber (optional, doesn't fail startup)
    from rhesis.backend.app.services.websocket import start_redis_subscriber, ws_manager

    try:
        await start_redis_subscriber(ws_manager)
        logger.info("🔌 WebSocket Redis subscriber started")
    except Exception as e:
        logger.warning(f"Failed to start WebSocket Redis subscriber: {e}")

    # Initialize Garak probe cache (optional, doesn't fail startup)
    from rhesis.backend.app.services.garak.cache import GarakProbeCache

    await GarakProbeCache.initialize()

    # Pre-warm Garak probe cache in background (non-blocking)
    # This ensures the first user request doesn't have to wait for probe enumeration
    import asyncio

    def _log_warm_task_exception(label: str):
        """Build a done-callback that logs (without re-raising) a failed pre-warm task.

        Shared by the Garak and OWASP background pre-warms below. Background
        asyncio tasks swallow exceptions unless something inspects
        `.result()`; this callback does that and logs instead, since a
        fire-and-forget cache pre-warm failing must never crash the app or
        propagate to the lifespan handler.
        """

        def _callback(t: asyncio.Task) -> None:
            try:
                t.result()
            except asyncio.CancelledError:
                pass  # Expected during shutdown
            except Exception as e:
                logger.error(f"{label} pre-warming task failed: {e}", exc_info=True)

        return _callback

    # Skip all warm-cache background work under the test suite. It's a
    # production-only optimization, but the test suite creates a fresh
    # TestClient (hence a fresh app lifespan) per test, so every one of the
    # ~hundreds of route tests would otherwise launch its own full-corpus
    # Garak enumeration (non-cancellable anyio.to_thread workers racing on a
    # cold shared Redis cache -- a CPU-bound pile-up that snowballs across
    # pytest-xdist workers and hangs the run) and, separately, its own OWASP
    # report PDF download + pdfminer parse (which can take up to a minute and
    # would otherwise repeat on every test's fresh lifespan). Tests that need
    # this data mock the service or use the (bounded, integration-marked)
    # live tests instead.
    _skip_warm_cache = os.environ.get("RHESIS_SKIP_GARAK_WARM_CACHE", "").lower() in (
        "1",
        "true",
        "yes",
    )

    if _skip_warm_cache:
        logger.info("Garak cache pre-warming skipped (RHESIS_SKIP_GARAK_WARM_CACHE set)")
    else:

        async def warm_garak_cache():
            """Background task to pre-warm Garak probe cache."""
            try:
                from rhesis.backend.app.services.garak import GarakProbeService

                service = GarakProbeService()
                await service.warm_cache()
                # Logging is handled by enumerate_probe_modules_cached
            except Exception as e:
                logger.warning(f"Garak cache pre-warming failed (non-fatal): {e}")

        # Launch as background task - store reference to prevent GC before completion
        # (per Python asyncio docs, tasks without references may be garbage collected)
        garak_cache_task = asyncio.create_task(warm_garak_cache())
        garak_cache_task.add_done_callback(_log_warm_task_exception("Garak cache"))

    if getattr(app.state, "mcp_server", None) is None:
        from rhesis.backend.app.mcp_server import setup_mcp_server

        setup_mcp_server(app)

    # Pre-warm OWASP report section cache in background (non-blocking)
    # This ensures the first user request doesn't have to wait for the report
    # PDF to be downloaded and parsed (can take up to a minute). Guarded by
    # the same env var as the Garak pre-warm above -- see that block's
    # comment for why the test suite must not pay for this at startup.
    if _skip_warm_cache:
        logger.info("OWASP cache pre-warming skipped (RHESIS_SKIP_GARAK_WARM_CACHE set)")
    else:

        async def warm_owasp_cache():
            """Background task to pre-warm the OWASP report section cache."""
            try:
                from rhesis.backend.app.services.owasp import (
                    OWASP_FRAMEWORKS,
                    list_category_summaries,
                )

                for framework in OWASP_FRAMEWORKS:
                    await asyncio.to_thread(list_category_summaries, framework)
            except Exception as e:
                logger.warning(f"OWASP cache pre-warming failed (non-fatal): {e}")

        owasp_cache_task = asyncio.create_task(warm_owasp_cache())
        owasp_cache_task.add_done_callback(_log_warm_task_exception("OWASP cache"))

    # Start MCP session manager (Mount doesn't propagate lifespan).
    # StreamableHTTPSessionManager.run() can only be called once per
    # instance, so create a fresh one each time the lifespan starts
    # (matters for test suites that restart the app multiple times).
    #
    # Use ``AsyncExitStack`` (not manual ``__aenter__``/``__aexit__``)
    # so the MCP context manager is entered and exited within a single
    # ``async with`` frame. ``StreamableHTTPSessionManager.run()`` wraps
    # an ``anyio.create_task_group()`` whose cancel scope is bound to the
    # asyncio task that entered it. Splitting enter/exit across the
    # ``yield`` of ``@asynccontextmanager`` makes the cleanup run via
    # ``agen.athrow()`` from a different task on SIGINT, which trips
    # anyio's "exit cancel scope in a different task" check.
    async with AsyncExitStack() as stack:
        mcp_server_obj = getattr(app.state, "mcp_server", None)
        if mcp_server_obj is not None:
            from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
            from mcp.server.transport_security import TransportSecuritySettings

            fresh_sm = StreamableHTTPSessionManager(
                app=mcp_server_obj,
                stateless=True,
                security_settings=TransportSecuritySettings(
                    enable_dns_rebinding_protection=False,
                ),
            )
            app.state.mcp_session_manager = fresh_sm
            await stack.enter_async_context(fresh_sm.run())
            logger.info("MCP session manager started")

        try:
            yield  # Application is running
        finally:
            # Shutdown order: MCP first (via stack.aclose()), then Redis/Garak/WS.
            # MCP is drained before Redis so any in-flight MCP frames that write
            # to Redis complete cleanly.
            # ``AsyncExitStack`` is used (not manual __aenter__/__aexit__) so
            # the MCP cancel scope is exited from the same asyncio task that
            # entered it, avoiding anyio's "exit cancel scope in a different
            # task" check on SIGINT.
            await stack.aclose()

            # Shutdown: Clean up Redis connections. The RPC listener goes first, or
            # it keeps reading from the closed connection.
            await connection_manager.stop_rpc_listener()
            if redis_manager.is_available:
                await redis_manager.close()

            # Close Garak cache Redis connection
            await GarakProbeCache.close()

            # Stop WebSocket Redis subscriber
            from rhesis.backend.app.services.websocket import stop_redis_subscriber

            await stop_redis_subscriber()


app = FastAPI(
    title="Rhesis Backend",
    description=get_api_description(),
    version=__version__,
    lifespan=lifespan,
)

# Rate limits: per-route decorators, plus DEFAULT_RATE_LIMIT on every other
# route through DefaultRateLimitMiddleware (registered below, inside CORS).
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from rhesis.backend.app.utils.rate_limit import DefaultRateLimitMiddleware, limiter

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


# Global exception handler for soft-deleted items
@app.exception_handler(ItemDeletedException)
async def deleted_item_exception_handler(request: Request, exc: ItemDeletedException):
    """Handle requests for soft-deleted items with HTTP 410 Gone."""
    import re

    # Convert model name from "TestRun" to "Test Run" (add space before capitals)
    model_name_display = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", exc.model_name)
    model_name_lower = model_name_display.lower()

    # Build response with item name if available
    response_content = {
        "detail": f"{model_name_display} has been deleted",
        "model_name": exc.model_name,
        "model_name_display": model_name_display,
        "item_id": exc.item_id,
        "table_name": exc.table_name,
        "restore_url": f"/recycle/{exc.table_name}/{exc.item_id}/restore",
        "can_restore": True,
        "message": (
            f"This {model_name_lower} has been deleted. You can restore it from the recycle bin."
        ),
    }

    # Include item name if available
    if exc.item_name:
        response_content["item_name"] = exc.item_name

    return JSONResponse(status_code=410, content=response_content)


# Global exception handler for not found items
@app.exception_handler(ItemNotFoundException)
async def not_found_item_exception_handler(request: Request, exc: ItemNotFoundException):
    """Handle requests for items that don't exist with HTTP 404 Not Found."""
    import re

    # Convert model name from "TestRun" to "Test Run" (add space before capitals)
    model_name_display = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", exc.model_name)
    model_name_lower = model_name_display.lower()

    # Get list URL from table name
    list_url = f"/{exc.table_name.replace('_', '-')}"

    # Build response
    response_content = {
        "detail": f"{model_name_display} not found",
        "model_name": exc.model_name,
        "model_name_display": model_name_display,
        "item_id": exc.item_id,
        "table_name": exc.table_name,
        "list_url": list_url,
        "message": (
            f"The {model_name_lower} you're looking for doesn't exist "
            "or you don't have permission to access it."
        ),
    }

    return JSONResponse(status_code=404, content=response_content)


# A dev session or dev run route's ``{code, message, fix}`` error.
@app.exception_handler(DevSessionProblem)
async def dev_session_problem_handler(request: Request, exc: DevSessionProblem):
    return await http_exception_handler(request, exc.http())


# A foreign id the caller may not use. Most routers already map ValueError to 400;
# this covers the ones that let it propagate.
@app.exception_handler(ForeignReferenceError)
async def foreign_reference_exception_handler(request: Request, exc: ForeignReferenceError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


# Global exception handler for quota-exceeded errors
@app.exception_handler(QuotaExceededError)
async def quota_exceeded_exception_handler(request: Request, exc: QuotaExceededError):
    """Handle quota-exceeded errors with HTTP 402 Payment Required.

    402, not 401/403/429: 401 and 403 clear the frontend session, which a
    quota cap should not do, and 429 means rate limiting, not "you've used
    up what your plan allows."

    Raised from two places that share this one shape: the ``require_quota``
    route dependency (``auth/quota_gates.py``), and the hosted-model token
    gate (``utils/user_model_utils.py``), which can also fire deep inside a
    request with no dependency involved -- Starlette's exception-handling
    middleware catches both the same way, since it wraps the whole request,
    not just route dependencies.

    Does NOT catch every raise site, though: a route wrapped by a decorator
    that swallows bare ``Exception`` before it reaches this middleware (e.g.
    ``@handle_database_exceptions``) never gets here. ``routers/user.py``'s
    ``create_user`` is one such case and builds this same response body
    itself via :func:`~rhesis.backend.app.quota.enforcement.quota_exceeded_response_body`
    rather than relying on this handler.
    """
    return JSONResponse(status_code=402, content=quota_exceeded_response_body(exc.verdict))


@app.exception_handler(ModelCallRefused)
async def model_call_refused_handler(request: Request, exc: ModelCallRefused):
    """A spend limit refused a model call: 503 until the UTC day rolls over, 429 for a
    few seconds when over a per-minute limit, or 413 for a request too large to send.

    Registered on the SDK base class so a refusal relayed from an upstream platform
    (``PlatformRefusedCall``) is answered the same way as one of ours. A JSONResponse
    rather than an HTTPException, whose 5xx detail the generic handler replaces.
    """
    if hasattr(exc, "retry_after_seconds"):
        retry_after = exc.retry_after_seconds()
    else:  # relayed from an upstream platform
        retry_after = seconds_until_reset() if getattr(exc, "resets_daily", True) else None
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return JSONResponse(
        status_code=getattr(exc, "http_status", None) or getattr(exc, "status_code", None) or 503,
        content={"error": getattr(exc, "error_code", "model_call_refused"), "message": str(exc)},
        headers=headers,
    )


# Global exception handler for request validation errors (422)
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handle FastAPI request validation errors with detailed logging."""
    # One warning line per bad field, and no traceback: a 422 is the caller
    # sending us the wrong shape, not a fault of ours to debug.
    log_validation_error(exc, request)

    # Return clean JSON response
    return create_validation_error_response(exc)


# Server-side failures: log in full, tell the client nothing but an error_id.
# Registered for both bases because FastAPI's HTTPException subclasses Starlette's
# but is looked up by exact class first.
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(FastAPIHTTPException, http_exception_handler)
app.add_exception_handler(Exception, unhandled_exception_handler)


# Added before CORS so a 429 still carries CORS headers.
app.add_middleware(DefaultRateLimitMiddleware)

# Configure CORS
_frontend_settings = get_frontend_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_frontend_settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # X-Request-ID must be exposed or browser JS cannot read the id it needs
    # to quote back to support.
    expose_headers=["X-Total-Count", "X-Test-Header", "X-Request-ID"],
)

# SESSION_SECRET_KEY is a required setting (see AuthSettings), so this fails
# fast at startup if it is missing — no insecure hardcoded fallback. Run
# `./rh dev init` to generate one for local development.
session_secret = get_auth_settings().session_secret_key

# The OAuth/SSO handshake cookie. The browser reaches it only through the
# frontend's BFF, so it lives on the frontend origin. Lax so the IdP's redirect
# back (a cross-site GET navigation) still carries it.
app.add_middleware(
    SessionMiddleware,
    secret_key=session_secret,
    session_cookie=OAUTH_COOKIE_NAME,
    max_age=OAUTH_COOKIE_MAX_AGE_SECONDS,
    same_site="lax",
    https_only=get_frontend_settings().secure_cookies,
)


# Add HTTPS redirect middleware
class HTTPSRedirectMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if "X-Forwarded-Proto" in request.headers:
            request.scope["scheme"] = request.headers["X-Forwarded-Proto"]
        return await call_next(request)


app.add_middleware(HTTPSRedirectMiddleware)

# Add telemetry middleware
app.add_middleware(TelemetryMiddleware)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-XSS-Protection"] = "0"

        if request.scope.get("scheme") == "https":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        return response


# Outermost middleware -- runs first on every response
app.add_middleware(SecurityHeadersMiddleware)

# Inside RequestIDMiddleware, so the request id is on the scope when it runs.
app.add_middleware(ProvenanceMiddleware)

# Answers OTLP ingest errors as google.rpc.Status, whichever layer raised them.
app.add_middleware(
    OTLPErrorMiddleware,
    retry_after_seconds=lambda: get_trace_ingest_settings().retry_after_seconds,
)

# Added last so it ends up outermost: every other middleware's log lines then
# carry the request id too.
app.add_middleware(RequestIDMiddleware)


class LoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        start_time = time.time()

        # Log request
        logger.info(f"Request started: {request.method} {request.url}")

        # Sanitize headers before logging to redact sensitive information
        from rhesis.backend.app.services.invokers.common.headers import HeaderManager

        sanitized_headers = HeaderManager.sanitize_headers(dict(request.headers))
        logger.debug(f"Request headers: {sanitized_headers}")

        try:
            response = await call_next(request)

            # Log response
            process_time = time.time() - start_time
            logger.info(
                f"Request completed: {request.method} {request.url} "
                f"- Status: {response.status_code} - Duration: {process_time:.3f}s"
            )

            return response
        except Exception as e:
            logger.error(
                f"Request failed: {request.method} {request.url} - Error: {str(e)}", exc_info=True
            )
            raise


# Add the middleware to the app
# app.add_middleware(LoggingMiddleware)


# Include routers. The baseline auth dependency is applied post-hoc by
# apply_auth_backstop(app) at the end of this module, once every router
# (core + EE) and app-level route has been registered.
for router in routers:
    app.include_router(router)

# MCP server (/mcp) is mounted inside the lifespan handler (see above), not at
# import time, so processes that only import the app object (e.g. the Celery
# architect worker) don't build/mount an endpoint they never serve.

# Bootstrap Enterprise Edition features (no-op when ee extra is not installed).
#
# This intentionally runs at module load time rather than inside the lifespan
# handler because `bootstrap_ee` calls `app.include_router(...)`. FastAPI
# generates the OpenAPI schema lazily on first request; registering routes
# inside lifespan (after schema generation could have already been triggered)
# produces subtle schema-caching issues in some environments. Keeping it here
# guarantees routes and their docs are visible from the very first request.
#
# The call is safe at import time because `ee_bootstrap.bootstrap_ee` wraps
# the EE import in `try/except ImportError`, so it is a no-op in Community
# mode or in any test environment where the `ee` extra is not installed.
from rhesis.backend.app.ee_bootstrap import bootstrap_ee

bootstrap_ee(app)


@app.get("/", include_in_schema=True)
@limiter.exempt
async def root():
    """Welcome endpoint with API status"""
    version_info = get_version_info()

    response_data = {
        "name": "Rhesis API",
        "status": "operational",
        **version_info,  # This will include version and optionally branch/commit
        "docs_url": "/docs",
        "redoc_url": "/redoc",
        "auth": {
            "login": "/auth/login",
            "callback": "/auth/callback",
            "logout": "/auth/logout",
        },
        "home": "/home",
        "api_usage": {
            "filtering": {
                "note": "When using curl, special characters in URLs need to be URL-encoded. "
                "For example:",
                "example": {
                    "encoded": "/tests/?%24filter=prompt_id%20eq%20'89905869-e8e9-4b2f-b362-"
                    "3598cfe91968'",
                    "unencoded": "/tests/?$filter=prompt_id eq '89905869-e8e9-4b2f-b362-"
                    "3598cfe91968'",
                    "note": "The $ character must be encoded as %24 when using curl. "
                    "Web browsers handle this automatically.",
                },
            }
        },
    }

    return JSONResponse(response_data)


@app.get("/health")
@limiter.exempt
async def health_check():
    """Liveness + lightweight dependency surfacing.

    The endpoint stays 200 even when a non-fatal dependency is
    degraded; orchestrators rely on this for liveness, not readiness.
    Per-dependency status appears in the body so dashboards and
    on-call can see which subsystem flapped without paging.

    The Redis replay store ("redis_replay_store") is surfaced because
    a Redis outage degrades:

    - magic link / password reset single-use enforcement (already in
      core); and
    - subject-token replay protection in /auth/token-exchange (EE).

    Both fall back to fail-open on outage, so the body field lets
    operators correlate replay-protection gaps with infra incidents.
    """
    try:
        from rhesis.backend.app.services.connector.redis_client import (
            redis_manager,
        )

        redis_status = "ok" if redis_manager.is_available else "degraded"
    except Exception:
        # Surfacing the fact that the probe itself failed is more
        # useful than swallowing the error -- it points at a config
        # problem (e.g. missing env var) rather than a Redis outage.
        redis_status = "unknown"

    return {
        "status": "ok",
        "redis_replay_store": redis_status,
    }


#: How long /ready waits for the database before reporting the pod not ready.
READINESS_TIMEOUT_SECONDS = 2.0

# How long the database may stay unreachable before this pod reports itself
# unready. Longer than a few probe periods on purpose: see readiness_check.
READINESS_GRACE_SECONDS = 30.0

# Last time this process reached the database. Seeded at import so a pod that
# has never reached it still goes unready once the grace window passes.
_last_db_contact = time.monotonic()


def _ping_database() -> None:
    """One round trip on a pooled connection. Runs in a worker thread."""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


@app.get("/ready")
@limiter.exempt
async def readiness_check():
    """Readiness: 503 once the database has been out of reach for a while.

    Kubernetes routes traffic by this and restarts by /health, which stays free
    of the database on purpose: a database outage must not look like a dead
    process to the liveness probe.

    One slow probe is not enough to go unready, and that is the whole design.
    Every replica shares one database, so a probe that fails on latency takes
    the entire fleet out of the Service at the same moment and ingress answers
    503 for everything, including the routes that need no database at all --
    a worse outcome than serving slowly, and the failure this endpoint exists
    to prevent. Under saturation the ping queues for a threadpool token and a
    pool checkout, so a timeout here means "busy", not "gone".

    A pod is therefore pulled only when it has had no contact at all for
    ``READINESS_GRACE_SECONDS``, which is the case a restart or a reschedule
    actually fixes: this pod's pool is wedged while its siblings are fine.

    ``abandon_on_cancel`` lets the timeout return at once instead of waiting
    for the stuck connection attempt to give up (connect_timeout is 10s).
    """
    global _last_db_contact

    try:
        await asyncio.wait_for(
            anyio.to_thread.run_sync(_ping_database, abandon_on_cancel=True),
            timeout=READINESS_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        unreachable_for = time.monotonic() - _last_db_contact
        if unreachable_for < READINESS_GRACE_SECONDS:
            logger.warning(
                "Readiness ping failed (%s: %s); still ready, last contact %.1fs ago",
                type(exc).__name__,
                exc,
                unreachable_for,
            )
            return {"status": "degraded", "database": "slow"}
        logger.error(
            "Readiness failing: no database contact for %.1fs (%s: %s)",
            unreachable_for,
            type(exc).__name__,
            exc,
        )
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "database": "unreachable"},
        )

    _last_db_contact = time.monotonic()
    return {"status": "ok", "database": "ok"}


# Defense-in-depth: append the baseline auth dependency to every non-public
# route. Runs last so it covers core routers, EE routers, and the app-level
# routes (/, /health, /ready) defined above.
apply_auth_backstop(app)

# Derive and cache the capability catalog from the now-complete route table.
# Must run after apply_auth_backstop so EE routes are already registered.
from rhesis.backend.app.auth.capabilities import register_capabilities

register_capabilities(app)

# PEP backstop: inject require_permission(capability) on every non-exempt route.
# Must run after register_capabilities so the capability map is warm (though the
# backstop derives caps independently via get_capability_for_route, keeping both
# in sync with the same deriver is belt-and-suspenders).
apply_authz_backstop(app)

# Inject the per-request affordance-context binder on every route whose response
# carries WithPermittedActions, so object-level permitted_actions populate
# automatically during serialization. Runs after all routers are registered.
apply_affordance_backstop(app)

# Ahead of the auth and authz dependencies inserted above.
apply_first_dependencies(app)

# $select on every route that declares it, applied to the serialized response. Runs
# last: it rebuilds each route's handler, which must see the dependencies added above.
from rhesis.backend.app.utils.select_projection import apply_select_projection

apply_select_projection(app)
