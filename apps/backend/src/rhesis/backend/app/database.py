import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Generator, Optional
from uuid import UUID

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from rhesis.backend.app.config.settings import (
    get_database_settings,
    get_read_database_url,
)
from rhesis.backend.app.provenance import attach_current_request

logger = logging.getLogger(__name__)


_TENANT_VARS_KEY = "_tenant_vars"
_SCOPE_KEY = "_scope"  # RequestScope stored on Session.info for async-safe access

# jit rides along: the app's reads are short, and once the planner costs one high (a
# per-trace probe over a few hundred traces) JIT compiles for 200-400 ms to save a few.
# Set per transaction, not as a startup option, so it survives a transaction pooler.
_SET_CONFIG_SQL = text("""
    SELECT
        set_config('app.current_organization', :org_id, true),
        set_config('app.current_user', :user_id, true),
        set_config('app.current_project', :project_id, true),
        set_config('jit', 'off', true)
""")


def _scope_to_guc_params(scope) -> dict:
    """Convert a RequestScope into the parameter dict for _SET_CONFIG_SQL.

    None values become empty strings: NULLIF(...) in the RLS policies treats an
    empty GUC as "no scope set" (migration / background-job passthrough).
    """
    return {
        "org_id": scope.organization_id or "",
        "user_id": scope.user_id or "",
        "project_id": scope.project_id or "",
    }


def _execute_set_config(executor, params: dict) -> None:
    """Run set_config for the tenant GUCs, tolerating missing-parameter errors.

    ``executor`` is either a Session (request/side-channel path) or a Connection
    (the after_begin re-apply path); both expose ``.execute``.
    """
    try:
        executor.execute(_SET_CONFIG_SQL, params)
    except Exception as e:
        logger.debug(f"Session variables set with potential creation: {e}")
        if "unrecognized configuration parameter" not in str(e).lower():
            raise


def _set_session_variables(
    db: Session, organization_id: str = "", user_id: str = "", project_id: str = ""
):
    """
    Set PostgreSQL session variables from raw id strings (side-channel / reset path).

    Always executes the SET call — the cost of a single ``set_config``
    round-trip is negligible compared to any query that follows.

    Uses is_local=true (transaction-scoped). Variables survive within a
    transaction but are cleared by db.commit(). The Session.after_begin
    listener (_reapply_tenant_vars) re-applies them at the start of every
    new transaction so that mid-request commits do not break RLS.

    This path records a plain params dict under ``_TENANT_VARS_KEY`` and does
    NOT store a RequestScope, so the ORM auto-filter / auto-stamp listeners stay
    inactive for callers using it directly (the documented side-channel
    requirement). The request/task path uses ``get_db_with_tenant_variables`` /
    ``_apply_scope_variables`` instead, which stores a single RequestScope.

    Args:
        db: SQLAlchemy session
        organization_id: Organization ID (defaults to empty string)
        user_id: User ID (defaults to empty string)
        project_id: Project ID (defaults to empty string)
    """
    params = {"org_id": organization_id, "user_id": user_id, "project_id": project_id}
    # Persist in session.info so after_begin can re-apply after each commit.
    db.info[_TENANT_VARS_KEY] = params
    _execute_set_config(db, params)


def _apply_scope_variables(db: Session, scope) -> None:
    """Apply the RLS GUCs from a RequestScope without storing a separate dict.

    Used by the request/task path. The scope itself lives under ``_SCOPE_KEY``
    and is the single source the after_begin listener re-applies from, so no
    parallel ``_TENANT_VARS_KEY`` dict is needed here.
    """
    if not db.in_transaction():
        # Beginning the transaction fires after_begin, which sets the GUCs from the stored
        # scope; setting them here as well would be a second, identical round trip.
        db.connection()
        return
    _execute_set_config(db, _scope_to_guc_params(scope))


# ---------------------------------------------------------------------------
# Scope-management quick reference
# ---------------------------------------------------------------------------
# Three public functions set RLS GUCs and/or the ORM auto-filter scope.
# Pick by answering one question:
#
#   Do you OWN the session for its entire lifetime?
#   (Celery task, WebSocket handler, script)
#       YES → bind_scope_to_session(db, org, user, project)
#              Sets GUCs + db.info['_scope'].  ORM auto-filter/stamp active
#              for the session's full lifetime.
#
#       NO  → Need project scope for ONE short block inside a request?
#
#               with temporary_project_scope(db, org, user, project):
#                   ...
#               # Saves and restores _scope + GUCs on exit — safe across
#               # internal db.commit() calls (after_begin re-applies correctly).
#
#             Need to re-apply GUCs after a mid-request db.commit()
#             without a context manager?
#               set_session_variables(db, org, user, project)
#
# NEVER use bind_scope_to_session inside a FastAPI request for a temporary
# project window.  Writing _scope leaks the project filter into every
# subsequent query on that session (silent empty-result bugs).
# ---------------------------------------------------------------------------
def scope_project_id(db: Session) -> str:
    """Read the session's active ``project_id`` in the form the session factory wants.

    Returns ``""`` when no project is in scope, matching the ``project_id`` default of
    ``get_db_with_tenant_variables`` / ``bind_scope_to_session``. Use this when spawning
    inner sessions for concurrent work so they inherit the caller's project scope.

    ``auth.rbac.project_id_from_scope`` answers the same question for authorization
    checks, but returns ``Optional[UUID]``.
    """
    scope = db.info.get(_SCOPE_KEY)
    project_id = getattr(scope, "project_id", None)
    return str(project_id) if project_id else ""


def no_project_scope_hint(db: Session) -> str:
    """Return a trailing explanation when *db* has no project in scope, else ``""``.

    For appending to "not found" messages on project-scoped entities. Under
    fail-closed project isolation a request with no active project sees only
    org-level (``project_id IS NULL``) rows, so a lookup for a project-scoped
    row misses no matter what id was passed. Saying so turns "your id is wrong"
    into "your request has no project scope" -- the distinction that otherwise
    costs an integrator a debugging session. Safe to expose: it describes the
    caller's own request scope, not whether any row exists.
    """
    if scope_project_id(db):
        return ""
    return (
        " (no project scope on this request -- project-scoped entities are invisible "
        "without one; set X-Project-Id, or exchange a token with a resource parameter)"
    )


def bind_scope_to_session(
    db: Session,
    organization_id: str = "",
    user_id: str = "",
    project_id: str = "",
) -> None:
    """Bind a full RequestScope (org, user, project) onto an existing session.

    Use this for **long-lived tenant sessions** — Celery tasks, WebSocket handlers,
    or any side-channel caller that owns a session for its entire lifetime and cannot
    wrap the work in ``get_db_with_tenant_variables``. It stores the RequestScope on
    ``Session.info['_scope']``, activating BOTH enforcement layers:

    - RLS GUCs (``app.current_organization`` / ``app.current_project``) — database-level
    - ORM auto-filter / auto-stamp listeners — SQLAlchemy-level

    Because ``_scope`` persists on the session, both layers remain active for the
    session's full lifetime and survive mid-request ``db.commit()`` calls.

    Do NOT use this for temporary project-scope windows inside a request (e.g. during
    onboarding where you shift to a project scope for one insert then return to
    org-level). The persisted ``_scope`` will leak into all subsequent queries on the
    same session. Use ``temporary_project_scope`` instead.
    """
    from rhesis.backend.app.scope import RequestScope

    scope = RequestScope(
        organization_id=organization_id or None,
        user_id=user_id or None,
        project_id=project_id or None,
    )
    db.info[_SCOPE_KEY] = scope
    _apply_scope_variables(db, scope)


@event.listens_for(Session, "after_begin")
def _reapply_tenant_vars(session: Session, transaction, connection) -> None:
    """
    Re-apply RLS GUCs at the start of every new transaction.

    set_config(..., is_local=true) is transaction-scoped: values are cleared
    when a transaction ends (commit or rollback). This listener re-applies
    the stored tenant vars so that code that calls db.commit() mid-request
    (e.g. Celery tasks, nested CRUD helpers) continues to be RLS-filtered
    on subsequent queries within the same session.

    Source of truth: the RequestScope under ``_SCOPE_KEY`` (request/task path),
    falling back to the ``_TENANT_VARS_KEY`` dict (side-channel callers that go
    through ``_set_session_variables`` directly).

    NOTE: This is intentionally NOT gated by RHESIS_DISABLE_SCOPE_LISTENER. That
    kill switch disables only the ORM-layer auto-filter/auto-stamp listeners; the
    RLS GUCs are the database-level security backstop and must keep being applied
    even when the ORM listeners are turned off. Disabling them would weaken, not
    relax, tenant isolation.
    """
    scope = session.info.get(_SCOPE_KEY)
    if scope is not None:
        params = _scope_to_guc_params(scope)
    else:
        params = session.info.get(_TENANT_VARS_KEY)
    if not params:
        return
    # Same handling as an explicit apply: this is now how a request's first transaction
    # gets its GUCs, so a real failure must surface rather than leave the transaction
    # aborted behind a later, unrelated error.
    _execute_set_config(connection, params)


def get_database_url() -> str:
    """Get the runtime (app user) database URL."""
    return get_database_settings().app_url


DATABASE_URL = get_database_url()

# How long a connection may sit inside a transaction doing nothing before
# Postgres closes it. A session that holds a transaction open and then stops
# working is always a bug: Postgres cannot vacuum past its snapshot, the pool
# slot is unusable, and any DDL on a table it touched queues behind it. One was
# found idle in transaction for twenty hours, silently blocking a schema
# migration -- with this set, the same leak fails loudly at the call site
# instead.
#
# The floor is the longest transaction the application legitimately holds open,
# which today is one test in sequential mode: ``jobs/execution/sequential.py``
# commits before each test but then hands the session to ``execute_test``, so
# the transaction reopens for that test's endpoint call and evaluation. Thirty
# minutes clears that with room to spare. Set to 0 to disable.
#
# Migrations are unaffected: alembic builds its own engine from ``admin_url``.
#
# The default is named separately from the configured value so a test can assert
# that the shipped default is a bound without the answer depending on whoever's
# ``.env`` is loaded -- disabling the timeout locally is allowed, and must not
# read as the default having been lost.
DEFAULT_IDLE_IN_TRANSACTION_TIMEOUT_MS = 30 * 60 * 1000
IDLE_IN_TRANSACTION_TIMEOUT_MS = int(
    os.getenv("DB_IDLE_IN_TRANSACTION_TIMEOUT_MS", str(DEFAULT_IDLE_IN_TRANSACTION_TIMEOUT_MS))
)

# Named rather than inlined so a test can assert the timeout is still here.
CONNECT_ARGS = {
    "connect_timeout": 10,  # Allow a bit more time
    # Set per process by start.sh (API, celery main, celery architect) and by
    # scripts/rh/services.sh in dev, so pg_stat_activity shows who holds which
    # connections.
    "application_name": os.getenv("RHESIS_PROCESS_ROLE", "rhesis-backend"),
    "keepalives_idle": "300",  # More aggressive keepalive
    "keepalives_interval": "10",  # Check more frequently
    "keepalives_count": "3",
    # Additional recommended settings
    "tcp_user_timeout": "30000",  # 30 second TCP timeout
    # Kills a session that leaked an open transaction. Sent as a startup option
    # so it covers every connection this engine opens, in every process that
    # imports it -- API, worker and scripts alike. PgBouncer drops startup options,
    # so a pooler sets the same limit itself (idle_transaction_timeout).
    "options": f"-c idle_in_transaction_session_timeout={IDLE_IN_TRANSACTION_TIMEOUT_MS}",
}

# Per process. Each worker class sets its own from its concurrency (apps/worker/start.sh),
# so replicas x processes x (size + overflow) stays under Postgres max_connections.
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "10"))
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "20"))


def _build_engine(url: str):
    return create_engine(
        url,
        pool_size=DB_POOL_SIZE,
        max_overflow=DB_MAX_OVERFLOW,
        pool_pre_ping=True,  # Keep this
        pool_recycle=3600,  # 1 hour instead of 30 min
        pool_timeout=10,  # Slightly shorter timeout
        connect_args=CONNECT_ARGS,
    )


def _build_session_factory(bind):
    return sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=bind,
        expire_on_commit=False,  # Do not expire objects after commit
    )


def _select_read_engine(read_url: str | None, primary_engine):
    """Replica engine when configured, else the primary engine (also reused by sessions)."""
    return _build_engine(read_url) if read_url else primary_engine


engine = _build_engine(DATABASE_URL)

# Connection event handlers removed - session variables are now set efficiently
# in the dependency injection system when needed, avoiding multiple DB round trips

SessionLocal = _build_session_factory(engine)

# Read-only endpoints use a second pool bound to the replica service when configured.
# Unset means no extra pool and the primary session factory is reused.
READ_DATABASE_URL = get_read_database_url()
read_engine = _select_read_engine(READ_DATABASE_URL, engine)
ReadSessionLocal = _build_session_factory(read_engine) if READ_DATABASE_URL else SessionLocal
Base = declarative_base()

# Use context vars to ensure isolation between requests
_current_tenant_organization_id: ContextVar[Optional[str]] = ContextVar(
    "organization_id", default=None
)
_current_tenant_user_id: ContextVar[Optional[str]] = ContextVar("user_id", default=None)

# Context variable to control soft delete filtering
_soft_delete_disabled: ContextVar[bool] = ContextVar("soft_delete_disabled", default=False)


def clear_tenant_context():
    """Clear the tenant context variables"""
    try:
        token1 = _current_tenant_organization_id.set(None)
        token2 = _current_tenant_user_id.set(None)
        # Return tokens for proper context var management
        return token1, token2
    except Exception as e:
        logger.debug(f"Error clearing tenant context: {e}")
        return None, None


def reset_session_context(db: Session):
    """
    Reset PostgreSQL session variables for row-level security.

    This function safely resets session variables to empty strings rather than NULL
    to prevent "unrecognized configuration parameter" errors. It's now more robust
    and handles cases where variables might not have been initialized.
    """
    try:
        # Clear stored vars first so after_begin does not re-apply them after reset.
        db.info.pop(_TENANT_VARS_KEY, None)

        # Reset to empty strings (not NULL) to prevent errors
        # Empty strings are safer than NULL for current_setting() calls
        _set_session_variables(db)

        # Also clear context vars for backward compatibility
        clear_tenant_context()

    except Exception as e:
        logger.debug(f"Error resetting RLS session context: {e}")


def set_session_variables(db: Session, organization_id: str, user_id: str, project_id: str = ""):
    """Set PostgreSQL RLS GUCs without activating the ORM auto-filter/auto-stamp listeners.

    This is the low-level primitive used by ``temporary_project_scope``. Prefer that
    context manager for temporary scope windows. Use this function directly only when
    you need explicit control over the before/after GUC values without a context manager.

    Does NOT write to ``db.info['_scope']``, so the ORM listeners stay dormant and
    there is no scope leakage into subsequent queries after you are done.
    """
    try:
        _set_session_variables(db, organization_id, user_id, project_id)
        logger.debug(
            f"Manually set session variables: org={organization_id}, user={user_id}, "
            f"project={project_id}"
        )

    except Exception as e:
        logger.warning(f"Failed to manually set session variables: {e}")
        raise


@contextmanager
def temporary_project_scope(
    db: Session, organization_id: str, user_id: str, project_id: str
) -> Generator[None, None, None]:
    """Temporarily shift the session to a specific project scope, then restore it.

    Use this when a single operation inside an ongoing request needs project-level
    scope (e.g. inserting an endpoint whose ``project_id`` must match
    ``app.current_project``) but the surrounding request runs at org-level with no
    active project.

    Saves and restores **both** layers of scope state:

    - ``db.info['_scope']`` (ORM auto-filter/auto-stamp + ``after_begin`` re-apply)
    - RLS GUCs (``app.current_organization`` / ``app.current_project``)

    This means any ``db.commit()`` inside the block (which triggers ``after_begin``)
    will re-apply the temporary project GUCs, not the caller's original no-project
    scope. On exit, the original ``_scope`` and GUCs are fully restored.

    Use ``bind_scope_to_session`` instead when you own a long-lived session (Celery
    task, WebSocket handler) and want scope active for the session's full lifetime.

    Example::

        with temporary_project_scope(db, organization_id, user_id, str(project.id)):
            db.add(Endpoint(...))
            db.flush()
    """
    from rhesis.backend.app.scope import RequestScope

    prev_scope = db.info.get(_SCOPE_KEY)
    prev_vars = db.info.get(_TENANT_VARS_KEY)

    temp_scope = RequestScope(
        organization_id=organization_id or None,
        user_id=user_id or None,
        project_id=project_id or None,
    )
    if prev_scope == temp_scope:
        # Already in this scope (a job's own session): setting it again and restoring it
        # would only cost two round trips.
        yield
        return

    db.info[_SCOPE_KEY] = temp_scope
    _apply_scope_variables(db, temp_scope)

    try:
        yield
    finally:
        if prev_scope is None:
            db.info.pop(_SCOPE_KEY, None)
            if prev_vars is not None:  # a side-channel scope; put back its project too
                _set_session_variables(
                    db, prev_vars["org_id"], prev_vars["user_id"], prev_vars["project_id"]
                )
            else:
                _set_session_variables(db, organization_id, user_id, "")
        else:
            db.info[_SCOPE_KEY] = prev_scope
            _apply_scope_variables(db, prev_scope)


def advisory_xact_lock(db: Session, key: str) -> None:
    """Hold a Postgres advisory lock on *key* until *db*'s transaction ends.

    For check-then-insert sequences: the commit that makes the new row visible is
    what lets the next caller in. Re-entrant within one session.
    """
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def sum_over_org_projects(
    db: Session, organization_id: str, user_id: str, count: Callable[[Optional[UUID]], int]
) -> int:
    """``count(None)`` for the org's project-less rows plus ``count(p)`` for every project.

    For org-wide totals over a table with project RLS, which shows one project's rows
    (plus project-less ones) at a time: each ``count(p)`` runs scoped to ``p``.
    """
    from rhesis.backend.app.crud.project import list_org_project_ids

    total = count(None)
    for project_id in list_org_project_ids(db, organization_id):
        with temporary_project_scope(db, organization_id, user_id, str(project_id)):
            total += count(project_id)
    return total


@contextmanager
def without_soft_delete_filter():
    """
    Context manager to temporarily disable soft delete filtering.

    This allows queries to include soft-deleted records within the context block.
    Useful for admin operations, data recovery, and debugging.

    Usage:
        with without_soft_delete_filter():
            # Queries here will include soft-deleted records
            all_users = db.query(User).all()
            deleted_tests = db.query(Test).filter(Test.deleted_at.isnot(None)).all()

    Example:
        # Normal query (excludes deleted)
        active_users = db.query(User).all()

        # With context manager (includes deleted)
        with without_soft_delete_filter():
            all_users = db.query(User).all()
    """
    token = _soft_delete_disabled.set(True)
    try:
        yield
    finally:
        _soft_delete_disabled.reset(token)


def is_soft_delete_disabled() -> bool:
    """
    Check if soft delete filtering is currently disabled.

    This function is used by the event listener and query builder to determine
    whether to apply soft delete filters.

    Returns:
        True if soft delete filtering is disabled, False otherwise
    """
    return _soft_delete_disabled.get(False)


class PrivilegedDatabaseRoleError(RuntimeError):
    """The runtime role skips row-level security (superuser or BYPASSRLS)."""


_RUNTIME_ROLE_SQL = text(
    "SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
)


def runtime_role_check_required(settings) -> bool:
    """Whether boot must refuse a privileged runtime role.

    Skipped for BACKEND_ENV=development (bare source checkouts) and DEV_MODE
    (the ./rh dev stack), which connect as the Postgres superuser.
    """
    return settings.backend_env != "development" and not settings.dev_mode


def assert_runtime_role_restricted(db) -> None:
    """Raise unless the connected role is subject to row-level security.

    ``db`` is a Session or Connection opened with the runtime (APP_DB_USER) credentials.
    """
    role, is_superuser, bypasses_rls = db.execute(_RUNTIME_ROLE_SQL).one()
    problem = "a superuser" if is_superuser else "BYPASSRLS" if bypasses_rls else None
    if problem is None:
        return
    raise PrivilegedDatabaseRoleError(
        f"Database role {role!r} (APP_DB_USER) is {problem}, so row-level security does not "
        "apply to it and tenant data is not isolated. Run the app as a NOSUPERUSER "
        "NOBYPASSRLS role with DML-only grants, and keep the privileged role in ADMIN_DB_USER "
        "for migrations. See https://docs.rhesis.ai/self-hosting/docker-compose#database"
    )


@contextmanager
def get_db() -> Generator[Session, None, None]:
    """
    Get a database session with transparent transaction management.

    For operations requiring tenant context, use get_db_with_tenant_variables().
    This function provides a basic session for operations like user lookup,
    token validation, and other non-tenant-specific queries.
    """
    db = SessionLocal()
    attach_current_request(db)
    try:
        yield db
        if db.in_transaction():
            db.commit()
    except Exception:
        if db.in_transaction():
            db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def get_read_db() -> Generator[Session, None, None]:
    """Read-only session on the replica when configured, else the primary.

    Rolls back instead of committing at exit, so a stray write from a read
    endpoint can never be persisted through this session.
    """
    db = ReadSessionLocal()
    attach_current_request(db)
    try:
        yield db
    finally:
        if db.in_transaction():
            db.rollback()
        db.close()


@contextmanager
def _tenant_session(
    organization_id: str,
    user_id: str,
    project_id: str,
    *,
    read_only: bool,
) -> Generator[Session, None, None]:
    from rhesis.backend.app.scope import RequestScope

    scope = RequestScope(
        organization_id=organization_id or None,
        user_id=user_id or None,
        project_id=project_id or None,
    )

    session_scope = get_read_db() if read_only else get_db()
    with session_scope as db:
        # Store the scope on Session.info as the SINGLE per-session source of
        # truth. The SQLAlchemy event listeners (auto_filter, auto_stamp) read it
        # via query.session.info / session.info regardless of whether the caller
        # is an async or sync route handler, and the after_begin listener
        # re-applies the RLS GUCs from this same object — no parallel _tenant_vars
        # dict is written on this path. The ContextVar (bind_scope) is only for
        # code that needs ambient scope without a DB session (scripts/tests).
        db.info[_SCOPE_KEY] = scope
        _apply_scope_variables(db, scope)
        try:
            yield db
            # Commit while db.info['_scope'] is still set. The finally below pops
            # it, and get_db()'s trailing commit would then flush deferred ORM
            # changes (e.g. ``test_set.attributes`` assigned last in
            # bulk_create_test_set) with auto_stamp seeing no scope, so RLS would
            # reject the unstamped row.
            if not read_only and db.in_transaction():
                db.commit()
        finally:
            # Pop the scope so nothing can read it after check-in. The RLS GUCs are
            # is_local=true, so the COMMIT above already dropped them -- resetting them
            # would cost two round trips per session. See tests/backend/db/test_session_overhead.py.
            db.info.pop(_SCOPE_KEY, None)


@contextmanager
def get_db_with_tenant_variables(
    organization_id: str = "", user_id: str = "", project_id: str = ""
) -> Generator[Session, None, None]:
    """
    Get a database session with tenant context automatically set.

    This is the centralized function used by both FastAPI dependencies and task system.
    It sets PostgreSQL RLS session variables AND stores a RequestScope on
    ``session.info`` so the auto-filter / auto-stamp listeners activate for the
    duration of the session.  The ContextVar is NOT bound here — Session.info is
    the authoritative source for all DB-bound work (FastAPI requests and Celery
    tasks).  Only explicit ``bind_scope()`` callers (scripts, tests) use the
    ContextVar path.

    Args:
        organization_id: Organization ID for session variables and scope
        user_id: User ID for session variables and scope
        project_id: Project ID for session variables and scope (optional)

    Yields:
        Session: Database session with tenant context set and RequestScope in
        ``session.info``
    """
    with _tenant_session(organization_id, user_id, project_id, read_only=False) as db:
        yield db


@contextmanager
def get_read_db_with_tenant_variables(
    organization_id: str = "", user_id: str = "", project_id: str = ""
) -> Generator[Session, None, None]:
    """Read-replica counterpart of :func:`get_db_with_tenant_variables`.

    Sets the same RequestScope and RLS GUCs, so auto-filtering and tenant
    isolation behave identically on the replica. The session is never committed.
    """
    with _tenant_session(organization_id, user_id, project_id, read_only=True) as db:
        yield db


# For tenant-aware operations, use get_db_with_tenant_variables()
# For read-only endpoints, use get_read_db_with_tenant_variables()
# For basic operations, use get_db() and pass tenant context to CRUD functions
