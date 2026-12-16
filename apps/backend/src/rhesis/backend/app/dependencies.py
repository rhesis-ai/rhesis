"""
Dependency injection functions for FastAPI.
"""

import logging
import uuid
from functools import lru_cache
from typing import Callable, NewType, Optional

import anyio
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.principal import (
    REQUEST_STATE_API_TOKEN_PROJECT_ID,
    REQUEST_STATE_AUTH_KIND,
    AuthKind,
)
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.constants import DEV_SESSION_HEADER
from rhesis.backend.app.database import get_db, get_db_with_tenant_variables
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.endpoint import EndpointService
from rhesis.backend.app.utils.rate_limit import hit_post_parse_limit

logger = logging.getLogger(__name__)


@lru_cache()
def get_endpoint_service() -> EndpointService:
    """
    Get or create an EndpointService instance.
    Uses lru_cache to maintain a single instance per process while still allowing
    for proper dependency injection and testing.

    Returns:
        EndpointService: The endpoint service instance
    """
    return EndpointService()


def per_user_rate_limit(rate: str, *, when: Optional[Callable[[Request], bool]] = None):
    """Route dependency limiting each account to *rate* on that route.

    Keyed on the authenticated user rather than the IP, so it holds behind a
    shared NAT or proxy. Runs as a dependency because the handlers name their
    body parameter ``request``, which slowapi's decorator needs for itself.
    *when*, if given, limits only the requests it returns True for.
    """

    def check(request: Request, current_user: User = Depends(require_current_user_or_token)):
        if when is not None and not when(request):
            return
        route_path = getattr(request.scope.get("route"), "path", None) or request.url.path
        hit_post_parse_limit(rate, namespace=f"user:{route_path}", key=str(current_user.id))

    return Depends(check)


def get_tenant_context(current_user: User = Depends(require_current_user_or_token)):
    """
    FastAPI dependency that provides tenant context for all entity endpoints.

    Returns a tuple of (organization_id, user_id) that can be passed directly
    to the super optimized CRUD functions, completely bypassing session variables.

    This is the core optimization that eliminates:
    - Complex session variable management
    - Redundant SHOW queries during entity creation
    - SET LOCAL commands and transaction complexity

    Performance improvement: Reduces entity creation from 3-4 seconds to ~100ms
    (remaining latency is Cloud SQL Proxy overhead, not application code).
    """
    organization_id = str(current_user.organization_id) if current_user.organization_id else None
    user_id = str(current_user.id) if current_user.id else None

    if not organization_id:
        raise HTTPException(status_code=403, detail="User must be associated with an organization")

    return organization_id, user_id


def assert_project_access(
    request: Request,
    current_user: User,
    project_id_str: str,
    db: Session | None = None,
    *,
    invalid_uuid_detail: str = "Invalid project_id format",
) -> str:
    """Validate that *current_user* may access *project_id_str*.

    Raises HTTPException(400) for invalid UUIDs, HTTPException(403) when the
    project does not exist, is soft-deleted, or the caller lacks membership
    (including org-ceiling role bypass via member:manage).

    When *db* is omitted a short-lived tenant-scoped session is opened so
    ``get_project_context`` can validate before the route session exists.
    """
    try:
        project_id = uuid.UUID(project_id_str)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail=invalid_uuid_detail)

    token_project_id_str = getattr(request.state, REQUEST_STATE_API_TOKEN_PROJECT_ID, None)
    if token_project_id_str and str(project_id) != token_project_id_str:
        raise HTTPException(
            status_code=403,
            detail="Token is scoped to a different project",
        )

    if not current_user.organization_id:
        raise HTTPException(status_code=403, detail="User must be associated with an organization")

    from rhesis.backend.app.models.project import Project
    from rhesis.backend.app.models.project_membership import ProjectMembership

    def _check(session: Session) -> None:
        membership = (
            session.query(ProjectMembership)
            .filter_by(
                project_id=project_id,
                user_id=current_user.id,
                organization_id=current_user.organization_id,
            )
            .first()
        )
        project = session.query(Project).filter_by(id=project_id).first()

        if project is None:
            raise HTTPException(
                status_code=403,
                detail=f"User is not a member of project {project_id}",
            )

        if membership is None:
            from rhesis.backend.app.auth.capabilities import Permission
            from rhesis.backend.app.auth.principal import resolve_principal_from_request
            from rhesis.backend.app.auth.rbac import authorize

            principal = resolve_principal_from_request(current_user, request)
            if not authorize(principal, Permission.Member.MANAGE, project_id=None, db=session):
                raise HTTPException(
                    status_code=403,
                    detail=f"User is not a member of project {project_id}",
                )

    # Cached like authorize(): a recent pass skips the session and both lookups. Membership
    # writes bust it per user, and deleting a project busts the whole organization.
    from rhesis.backend.app.auth.principal import resolve_principal_from_request
    from rhesis.backend.app.auth.rbac import _scope_fingerprint
    from rhesis.backend.app.services.permission_cache import get_permission_cache

    cache = get_permission_cache()
    cache_key = (
        current_user.id,
        current_user.organization_id,
        project_id,
        _scope_fingerprint(resolve_principal_from_request(current_user, request)),
    )
    if cache.has_project_access(*cache_key):
        return str(project_id)

    if db is not None:
        _check(db)
    else:
        org_id = str(current_user.organization_id)
        user_id_str = str(current_user.id) if current_user.id else ""
        with get_db_with_tenant_variables(org_id, user_id_str, "") as session:
            _check(session)

    try:
        cache.set_project_access(*cache_key)
    except Exception as exc:
        logger.warning("assert_project_access: cache set failed (non-fatal): %s", exc)
    return str(project_id)


def _same_project(left: str, right: str) -> bool:
    try:
        return uuid.UUID(left) == uuid.UUID(right)
    except ValueError:
        return False


def session_project_context(
    request: Request,
    current_user: User,
    session_header: str,
    explicit_project_id: Optional[str] = None,
    db: Session | None = None,
) -> str:
    """The project of the active dev session named by ``X-Rhesis-Session``.

    The session must be in the caller's organization, active, and in a project the caller
    belongs to. A project-bound token or an ``X-Project-Id`` naming another project is a
    403. Marks the request so ``get_tenant_db_session`` records new rows under the session.
    """
    from rhesis.backend.app.services.dev_session.errors import (
        DevSessionProblem,
        session_not_found,
        session_project_mismatch,
    )
    from rhesis.backend.app.services.dev_session.scope import active_session_project

    try:
        session_id = uuid.UUID(session_header)
    except ValueError:
        raise session_not_found().http() from None
    if not current_user.organization_id:
        raise HTTPException(status_code=403, detail="User must be associated with an organization")
    organization_id, user_id = str(current_user.organization_id), str(current_user.id)

    try:
        if db is not None:
            project_id = active_session_project(db, organization_id, user_id, session_id)
        else:
            with get_db_with_tenant_variables(organization_id, user_id, "") as session:
                project_id = active_session_project(session, organization_id, user_id, session_id)
    except DevSessionProblem as problem:
        raise problem.http() from problem

    if explicit_project_id and not _same_project(explicit_project_id, project_id):
        raise session_project_mismatch().http()
    # Also refuses a token bound to another project, as an X-Project-Id mismatch is.
    assert_project_access(request, current_user, project_id, db)
    request.state.dev_session_id = str(session_id)
    return project_id


def work_project_context(
    request: Request, current_user: User, project_id: Optional[str]
) -> Optional[str]:
    """The project of a call that sends checkout context (``WORK_HEADERS``), or None.

    A write also opens or joins the caller's group for that checkout and branch and marks
    the request so ``get_tenant_db_session`` records new rows under it.
    """
    from rhesis.backend.app.services.dev_session import context
    from rhesis.backend.app.services.dev_session.errors import DevSessionProblem

    repo = context.repo_context(request.headers)
    if repo is None or not context.applies_to(request):
        return None
    if not current_user.organization_id:
        raise HTTPException(status_code=403, detail="User must be associated with an organization")
    organization_id, user_id = str(current_user.organization_id), str(current_user.id)
    try:
        with get_db_with_tenant_variables(organization_id, user_id, "") as db:
            return context.resolve(request, current_user, repo, project_id, db)
    except DevSessionProblem as problem:
        raise problem.http() from problem


def get_project_context(
    request: Request,
    current_user: User = Depends(require_current_user_or_token),
    x_project_id: Optional[str] = Header(
        default=None,
        alias="X-Project-Id",
        description=(
            "Optional project scope for the request. When supplied, all reads are filtered "
            "to the given project (plus org-wide rows with project_id = NULL) and all writes "
            "are stamped with this project_id. "
            "Value must be a valid UUID that matches an existing project the authenticated user "
            "is a member of; non-members receive **403**. "
            "If omitted, the project_id bound to the API token (if any) is used as a fallback. "
            "If neither is present the request runs without a project scope and sees only "
            "org-level rows (project_id = NULL); project-scoped rows are NOT returned "
            "(fail-closed)."
        ),
    ),
) -> Optional[str]:
    """
    FastAPI dependency that resolves the active project_id for the current request.

    Resolution order:
      1. ``X-Project-Id`` request header (explicit override)
      2. ``token.project_id`` from the API token used for authentication
         (stored on ``request.state.api_token_project_id`` by the auth layer)
      3. The project of the dev session named by ``X-Rhesis-Session`` (see
         :func:`session_project_context`); 1 and 2 must name the same project
      4. The project of the repository the call's checkout headers name (see
         :func:`work_project_context`)
      5. ``None`` — request is not scoped to a specific project

    When both an explicit header and a project-scoped token are present, the
    values must match — a project-scoped token cannot be used to access a
    different project (403).

    Scope source determines strictness:

    * **Project-scoped API token** — the token *asserts* a project (it is a
      credential, not a UI hint). A stale/mismatched/non-member project is a hard
      **403**.
    * **Header sent with an API token or API client** (e.g. the SDK's
      ``RHESIS_PROJECT_ID``) — the caller named the project on purpose, so a
      project it cannot enter is also a hard **403**. Degrading would hide the
      mistake behind empty lists and 404s.
    * **Ambient header from a browser session** (the ``rh_active_project_id`` cookie
      forwarded as ``X-Project-Id``) — the header is only a hint. A stale or
      unauthorized value must not lock the user out of every endpoint, so it
      **degrades to no project scope** (returns ``None``) instead of raising. The
      request then runs org-level scoped; RLS stays fail-closed to org-level rows
      (``project_id = NULL``), so nothing leaks — the frontend simply drops the
      stale cookie on its next fetch.

    Returns:
        The project UUID as a string, or None if no project scope was requested
        (or an ambient scope was stale and degraded). When None, the request is
        fail-closed to org-level rows (project_id = NULL) only -- project-scoped
        rows are not visible.
    """
    # 1. Prefer explicit header (FastAPI already parsed it via the Header() annotation)
    explicit_project_id = x_project_id or request.headers.get("X-Project-Id")
    token_project_id = getattr(request.state, REQUEST_STATE_API_TOKEN_PROJECT_ID, None)

    # 3. A dev session names its project too; it must agree with 1 and 2.
    session_header = request.headers.get(DEV_SESSION_HEADER)
    if session_header:
        return session_project_context(request, current_user, session_header, explicit_project_id)

    # 4. The rhesis CLI says which checkout and branch the call is for: the project comes from
    # the repository, and a write joins that checkout and branch's group of work.
    work = work_project_context(request, current_user, explicit_project_id or token_project_id)
    if work:
        return work

    # 2. Fall back to the project bound to the API token
    project_id_str = explicit_project_id or token_project_id

    if not project_id_str:
        return None

    # A token names its project on purpose — keep it strict (may raise 400/403, including
    # the token/header mismatch check inside assert_project_access).
    if token_project_id or getattr(request.state, REQUEST_STATE_AUTH_KIND, None) == AuthKind.TOKEN:
        return assert_project_access(
            request,
            current_user,
            project_id_str,
            invalid_uuid_detail="Invalid X-Project-Id format",
        )

    # Browser session header (cookie-derived hint). A stale/invalid value degrades to
    # org-level scope instead of hard-locking the user out of unrelated endpoints.
    try:
        return assert_project_access(
            request,
            current_user,
            project_id_str,
            invalid_uuid_detail="Invalid X-Project-Id format",
        )
    except HTTPException as exc:
        if exc.status_code in (400, 403):
            logger.info(
                "Ignoring stale/unauthorized ambient X-Project-Id %r for user %s "
                "(status %s: %s); falling back to org-level scope.",
                project_id_str,
                getattr(current_user, "id", None),
                exc.status_code,
                exc.detail,
            )
            return None
        raise


def _commits_before_response(session_dependency: Callable) -> Callable:
    """Build a step that commits ``session_dependency``'s session before the response is sent.

    FastAPI runs a default-scope ``yield`` dependency's exit code after the response is sent, so a
    client acting on a 200 straight away could still read the old state. Depended on
    with ``scope="function"``, this step exits once the handler and serialization are
    done. The session itself stays request-scoped and open until after the response,
    because streamed bodies and background tasks keep using it.
    """

    # Sync on purpose: FastAPI runs a sync dependency's exit on its own thread limiter, so
    # a commit holding a pooled connection never waits behind a saturated threadpool.
    def commit(db: Session = Depends(session_dependency)):
        yield db
        if db.in_transaction():
            db.commit()

    return commit


def _request_db_session():
    with get_db() as db:
        yield db


_commit_db_session = _commits_before_response(_request_db_session)


async def get_db_session(
    db: Session = Depends(_commit_db_session, scope="function"),
) -> Session:
    """
    FastAPI dependency that provides a database session directly.

    Writes are committed before the response is sent; see ``_commits_before_response``.

    Returns:
        Session: The database session
    """
    return db


async def bind_usage_attribution(tenant_context: tuple = Depends(get_tenant_context)):
    """
    FastAPI dependency that names the org to bill for LLM tokens this request spends.

    ``async def`` on purpose, and it must stay that way. A sync dependency
    runs in the anyio threadpool, so a ContextVar it sets is invisible to the
    request's own task -- that is exactly why ``app.scope``'s ContextVar is
    documented as unusable from request handlers. An async dependency runs in
    the request task, so both async and sync route handlers see the binding,
    as does anything they hand to ``asyncio.to_thread``.

    Attached to ``get_tenant_db_session`` rather than to individual routes:
    any endpoint that touches tenant data goes through it, and attribution
    that has to be remembered per route is the problem this replaces. A route
    that spends tokens without it shows up in the logs under
    ``usage.unattributed`` rather than silently going uncounted.
    """
    from rhesis.backend.app.usage_attribution import bind_usage_org, reset_usage_org

    organization_id, _ = tenant_context
    token = bind_usage_org(organization_id)
    try:
        yield
    finally:
        reset_usage_org(token)


def _request_tenant_db_session(
    request: Request,
    tenant_context: tuple = Depends(get_tenant_context),
    project_id: Optional[str] = Depends(get_project_context),
):
    from rhesis.backend.app.services.dev_session.scope import bind_dev_session

    organization_id, user_id = tenant_context

    with get_db_with_tenant_variables(organization_id, user_id, project_id or "") as db:
        bind_dev_session(db, getattr(request.state, "dev_session_id", None))
        yield db


_commit_tenant_db_session = _commits_before_response(_request_tenant_db_session)


async def get_tenant_db_session(
    _usage_attribution: None = Depends(bind_usage_attribution),
    db: Session = Depends(_commit_tenant_db_session, scope="function"),
) -> Session:
    """
    FastAPI dependency that provides a database session with automatic session variables.

    Sets PostgreSQL RLS session variables AND stores a RequestScope on
    ``session.info['_scope']`` so the auto-filter / auto-stamp listeners are
    active for the lifetime of the request.  The ContextVar is NOT bound here;
    Session.info is the authoritative source for all DB-bound work.

    Also pulls in ``bind_usage_attribution`` so LLM calls made anywhere under
    this request accrue their tokens to the right organization.

    Writes are committed before the response is sent; see ``_commits_before_response``.

    Returns:
        Session: The database session with full tenant context set
    """
    return db


def get_current_organization(
    tenant_context: tuple = Depends(get_tenant_context),
    db: Session = Depends(get_tenant_db_session),
) -> Organization:
    """
    FastAPI dependency resolving the authenticated user's organization row.

    Shared by any endpoint that needs the actual `Organization` object (not
    just the id) -- e.g. to pass into `FeatureRegistry`/`QuotaRegistry`
    lookups. Both dependencies resolve through the same
    `require_current_user_or_token` call (FastAPI deduplicates it), so the
    organization id always comes from the authenticated tenant context,
    never user-supplied input.

    Raises:
        HTTPException: 403 if there is no organization context, or the
            organization row cannot be found.
    """
    organization_id, _user_id = tenant_context
    if not organization_id:
        raise HTTPException(
            status_code=403,
            detail="Organization context required",
        )
    org = db.get(Organization, organization_id)
    if org is None:
        raise HTTPException(
            status_code=403,
            detail="Organization not found",
        )
    return org


def get_current_organization_optional(
    current_user: User = Depends(require_current_user_or_token),
    db: Session = Depends(get_db_session),
) -> Optional[Organization]:
    """Return the caller's organization, or ``None`` if they have none yet.

    Unlike :func:`get_current_organization`, this never raises on a missing
    org -- it returns ``None`` so endpoints like ``GET /features`` can
    degrade gracefully for users mid-onboarding (no org created yet)
    instead of 403-ing.

    Why this cannot resolve the org through the tenant context (see
    :func:`get_tenant_context`): users mid-onboarding are exactly the
    constituency here, and the tenant context raises 403 when
    ``organization_id`` is missing -- routing through it would reintroduce
    the 403 this dependency exists to avoid. The org id still comes from the
    same authenticated user record (both dependencies deduplicate
    ``require_current_user_or_token``), never from user-supplied input, so
    the security invariant documented on :func:`get_current_organization`
    holds in substance. The plain (non-tenant-scoped) session is safe
    because we only read the row by primary key, not run tenant-filtered
    queries. Downstream consumers accept ``None`` by design: the default
    providers return the community/free-tier state for an org-less user.
    """
    if not current_user.organization_id:
        return None
    return db.get(Organization, current_user.organization_id)


async def bind_affordance_context(
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """Bind the per-request context for server-driven object-level affordances.

    Injected post-registration by ``main.apply_affordance_backstop`` on every route
    whose ``response_model`` carries
    :class:`~rhesis.backend.app.schemas.affordances.WithPermittedActions`. The
    mixin's validator fills ``permitted_actions`` during response serialization by
    reading the context bound here, so no router needs an explicit call.

    Deliberately ``async``: a sync (threadpool) dependency would set the ContextVar
    in a worker thread's context, invisible to response serialization on the event
    loop. As an async ``yield`` dependency it runs in the request's event-loop
    context, and FastAPI serializes the response *inside* the dependency exit stack
    — so the value is live during serialization and reset immediately after. The
    ``db``/``current_user`` dependencies are the same callables the affordance
    routers already declare, so FastAPI deduplicates them (no second session).
    """
    from rhesis.backend.app.auth.affordances import (
        current_affordance_context,
        reset_affordance_context,
        set_affordance_context,
    )

    token = set_affordance_context(current_user, request, db)
    try:
        # Resolve effective caps now, in the threadpool: this dependency is async so
        # the ContextVar is visible to serialization, but effective_permissions() is
        # sync DB/Redis I/O that must not run on the event loop, and running it lazily
        # during serialization would put it there.
        ctx = current_affordance_context()
        if ctx is not None:
            await anyio.to_thread.run_sync(ctx.precompute)
        yield
    finally:
        reset_affordance_context(token)


def get_db_with_tenant_context(
    tenant_context: tuple = Depends(get_tenant_context),
    project_id: Optional[str] = Depends(get_project_context),
):
    """
    FastAPI dependency that provides both a database session and tenant context.

    Automatically sets PostgreSQL session variables for RLS policies while
    also providing explicit tenant context parameters.

    Returns:
        tuple: (db_session, organization_id, user_id)
    """
    organization_id, user_id = tenant_context

    with get_db_with_tenant_variables(organization_id, user_id, project_id or "") as db:
        yield db, organization_id, user_id


#: A ``Session`` an ``async def`` handler has promised to touch only inside
#: ``anyio.to_thread.run_sync``. See :func:`get_off_loop_tenant_session`.
OffLoopSession = NewType("OffLoopSession", Session)


def get_off_loop_tenant_session(
    db: Session = Depends(get_tenant_db_session),
) -> OffLoopSession:
    """Tenant session for an ``async def`` handler that only uses it in a worker thread.

    An ``async def`` handler runs on the event loop, where one psycopg call blocks
    every other request in the worker process. A handler that has to stay async (it
    awaits an LLM, an outbound HTTP call or a stream) and still needs the database
    declares this instead of ``get_tenant_db_session`` and does every session
    operation through ``await anyio.to_thread.run_sync(...)``. The ``OffLoopSession``
    annotation is that promise made visible: ``tests/backend/test_no_sync_db_on_loop.py``
    fails on a plain ``Session`` in a coroutine handler and cannot check the promise
    itself, so code review does.

    The object is the very session ``get_tenant_db_session`` returns, so FastAPI's
    per-request dedup and the test suite's dependency overrides still apply.
    Deliberately ``def``: FastAPI then resolves it in the threadpool, which is also
    what tells the guard test the Session below it never reaches the loop.
    """
    return OffLoopSession(db)


def get_off_loop_db_session(db: Session = Depends(get_db_session)) -> OffLoopSession:
    """``get_db_session`` counterpart of :func:`get_off_loop_tenant_session`."""
    return OffLoopSession(db)


# Backward compatibility alias for requirement endpoints
def get_requirement_context(current_user: User = Depends(require_current_user_or_token)):
    """
    DEPRECATED: Use get_tenant_context instead.
    Kept for backward compatibility with requirement endpoints.
    """
    return get_tenant_context(current_user)
