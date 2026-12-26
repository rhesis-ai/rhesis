"""
SQLAlchemy event listeners for automatic tenant scope filtering and stamping.

TWO LISTENERS
-------------
1. auto_filter  (Session.do_orm_execute)
   Adds WHERE organization_id = ... (and project_id logic) to every SELECT, UPDATE,
   and DELETE issued through the Session: db.query(...), db.execute(select(...)),
   db.scalars(...), Query.update()/.delete(), and relationship lazy/eager loads.
   Uses with_loader_criteria() so the predicate follows an entity everywhere it
   occurs - joins, subqueries, aliases, and loader-triggered secondary queries -
   without needing to touch every call site.

2. auto_stamp  (Session.before_flush)
   Before every flush, fills organization_id / user_id / project_id from the ambient
   RequestScope on pending ORM objects when the column is present and the value is None.
   Bypass does NOT affect stamping.

COVERAGE NOTES
--------------
This used to run on Query.before_compile, which only fires for the legacy db.query(...)
API - db.execute(select(...)) went unfiltered at the ORM layer (RLS was the only
backstop for that path). do_orm_execute fires for every Session.execute() call,
including the internal one legacy Query.all()/.update()/.delete() issue under the
hood (Query has been built on the unified execution path since SQLAlchemy 1.4), so
one listener now covers all of it, plus relationship loads that before_compile could
not reach at all.

TENANT-SCOPED CLASSES
----------------------
The set of classes to filter is derived from the actual mapped columns
(has_organization_id / has_project_id in query_utils.py) - not a hand-maintained
per-model registry. It is rebuilt lazily whenever a new class is mapped, so models
imported after this module registers its listeners (the EE models, mapped during EE
bootstrap) are covered too; nobody has to remember to add them anywhere.
SHARED_ROW_TABLES lists tables whose NULL-organization rows are global (built-in
roles) and stay visible to every org, matching their RLS policy.

EXEMPT_TABLES is the one deliberate override: Token has a real organization_id column
but must stay queryable by its raw value before any scope is known, so it is
force-excluded despite otherwise matching. User and Organization need no override - they
are excluded because they lack the column outright (User's organization_id is a plain
FK, not something the identity lookup path filters on; Organization has no such column
since it's the org table itself). Keeping all three in EXEMPT_TABLES matches the
original design intent even though only Token is load bearing today.

KNOBS
-----
RHESIS_DISABLE_SCOPE_LISTENER=1   Kill switch. Both filter and stamp are no-ops.
                                   Local/development only: it is honoured only for
                                   BACKEND_ENV=local/development and ignored on any
                                   hosted deployment (staging or production), so it
                                   can never turn off tenant scoping there.
                                   Scope ONLY of this switch: the ORM-layer
                                   auto_filter / auto_stamp listeners. It does NOT
                                   disable the PostgreSQL RLS GUCs (set in
                                   database.py + re-applied by _reapply_tenant_vars);
                                   RLS remains the security backstop regardless.

RHESIS_SCOPE_STRICT_MODE=1        Raise UnboundScopeError when a statement touches a
                                   tenant table and no organization is bound. On in the
                                   backend tests. Local/development only; the kill switch
                                   and bypass_tenant_filter() win. set_session_variables
                                   counts as bound.

BYPASS
------
Admin / cross-org reads: bypass_tenant_filter() context manager (scope.py). Disables
auto_filter for its block; auto_stamp is unaffected.

KNOWN LIMITATIONS
-----------------
- Session.bulk_insert_mappings / bulk_save_objects skip before_flush; auto-stamp
  does NOT fire, and they also skip do_orm_execute, so auto-filter does not apply
  either. Payloads must include organization_id / user_id / project_id.
- Raw SQL INSERT/UPDATE/DELETE bypasses both listeners. Add explicit WHERE clauses
  or rely on RLS (Phase 5).
- Background scripts run outside get_db_with_tenant_variables; call bind_scope()
  explicitly before writing to tenant tables.
"""

import logging
import os
import threading
from collections import OrderedDict
from enum import Enum

from sqlalchemy import and_, event, or_
from sqlalchemy.orm import Mapper, Session, with_loader_criteria
from sqlalchemy.sql import visitors

from rhesis.backend.app.constants import DEV_WORK_INFO_KEY

logger = logging.getLogger(__name__)

# Tables force-excluded from auto_filter despite matching column presence.
# Rationale per table is in the module docstring (TENANT-SCOPED CLASSES) - Token
# is the only load-bearing entry; User/Organization are already excluded by
# column absence and are listed here defensively.
EXEMPT_TABLES = frozenset({"user", "organization", "token"})

# Tables exempt from the PROJECT predicate only (org filtering still applies).
#
# project_membership is the access-control join table: it must be queryable by
# org scope ALONE, before any project is resolved (e.g. get_project_context
# decides which project a user may use by reading this table, and the project
# switcher lists a user's memberships across ALL projects). Applying a project
# filter here would make membership invisible whenever the active project does
# not match, breaking project resolution. It carries org isolation only.
PROJECT_FILTER_EXEMPT_TABLES = frozenset({"project_membership"})

# Tables whose organization_id IS NULL rows are shared by every org (built-in roles).
SHARED_ROW_TABLES = frozenset({"role"})


class TenantKind(str, Enum):
    """Which tenant criteria a mapped class gets."""

    PROJECT = "project"
    #: A NOT NULL project_id, which can't hold org-level rows.
    PROJECT_REQUIRED = "project_required"
    SHARED = "shared"
    ORG = "org"


# (model_cls, criteria kind) pairs; None until the first statement or after a new mapping.
_tenant_classes = None

# with_loader_criteria options per (organization_id, project_id). Building them costs a lambda
# analysis per tenant class (~40) on every statement; reusing them costs nothing, since they
# hold only the scope values. The generation drops options built from an older class list.
_OPTIONS_CACHE_SIZE = 1024
_options_by_scope: "OrderedDict[tuple, tuple]" = OrderedDict()
_options_generation = 0
_options_lock = threading.Lock()

# Guard against duplicate listener registration (e.g. test reloads, hot-reload)
_listeners_registered: bool = False

# Key under which RequestScope is stored in Session.info (mirrors _SCOPE_KEY in database.py)
_SESSION_SCOPE_KEY = "_scope"

# Where set_session_variables stores the RLS variables (_TENANT_VARS_KEY in database.py)
_SESSION_TENANT_VARS_KEY = "_tenant_vars"


class UnboundScopeError(RuntimeError):
    """A statement touched a tenant table with no organization bound (strict mode)."""


def _scope_from_session(session):
    """
    Read the active RequestScope preferring Session.info over ContextVar.

    Session.info is set by get_db_with_tenant_variables() and is visible to
    SQLAlchemy event listeners regardless of whether the caller is a sync or
    async route handler (no ContextVar thread-boundary issue).

    Falls back to the ContextVar for Celery tasks, background scripts, and any
    path that binds scope explicitly without going through a DB session.
    """
    from rhesis.backend.app.scope import current_scope

    scope = session.info.get(_SESSION_SCOPE_KEY)
    if scope is not None:
        return scope
    return current_scope()


def _kill_switch_set() -> bool:
    """Return True when RHESIS_DISABLE_SCOPE_LISTENER=1 is set in the environment."""
    return os.environ.get("RHESIS_DISABLE_SCOPE_LISTENER", "").lower() in ("1", "true")


def _kill_switch_active() -> bool:
    """Return True when the scope-listener kill switch is set and honoured.

    The switch is a local/development debugging escape hatch. It is honoured only
    for BACKEND_ENV=local/development, so it can never turn off tenant scoping on
    a hosted deployment (staging or production), no matter how the environment is
    set.
    """
    if not _kill_switch_set():
        return False
    from rhesis.backend.app.config.settings import get_application_settings

    return get_application_settings().is_local_development


def _strict_mode_active() -> bool:
    """Return True when RHESIS_SCOPE_STRICT_MODE is set, in local/development only."""
    if os.environ.get("RHESIS_SCOPE_STRICT_MODE", "").lower() not in ("1", "true"):
        return False
    from rhesis.backend.app.config.settings import get_application_settings

    return get_application_settings().is_local_development


def _raise_if_unbound(orm_execute_state) -> None:
    """Strict mode: refuse a tenant-table statement on a session with no organization."""
    if (orm_execute_state.session.info.get(_SESSION_TENANT_VARS_KEY) or {}).get("org_id"):
        return
    tenant_tables = {model_cls.__table__ for model_cls, _ in tenant_classes()}
    touched = {
        element.name
        for element in visitors.iterate(orm_execute_state.statement)
        if element in tenant_tables
    }
    if touched:
        raise UnboundScopeError(
            f"No organization bound for a query on {', '.join(sorted(touched))}. Open the "
            "session with get_db_with_tenant_variables() or call bind_scope_to_session()."
        )


def _build_tenant_classes():
    """
    Enumerate mapped classes needing the org/project WHERE predicate.

    Returns a list of (model_cls, TenantKind) tuples.
    """
    from rhesis.backend.app.models.base import Base
    from rhesis.backend.app.utils.query_utils import has_organization_id, has_project_id

    tenant_classes = []
    for mapper in Base.registry.mappers:
        model_cls = mapper.class_
        tablename = getattr(model_cls, "__tablename__", None)
        if tablename in EXEMPT_TABLES:
            continue
        if not has_organization_id(model_cls):
            continue
        if has_project_id(model_cls) and tablename not in PROJECT_FILTER_EXEMPT_TABLES:
            nullable = _project_id_nullable(model_cls)
            kind = TenantKind.PROJECT if nullable else TenantKind.PROJECT_REQUIRED
        elif tablename in SHARED_ROW_TABLES:
            kind = TenantKind.SHARED
        else:
            kind = TenantKind.ORG
        tenant_classes.append((model_cls, kind))
    return tenant_classes


def _project_id_nullable(model_cls) -> bool:
    """Whether ``model_cls`` can hold org-level rows (``project_id IS NULL``)."""
    column = model_cls.__table__.columns.get("project_id")
    return column is None or column.nullable


def _invalidate_tenant_classes(*_args):
    global _tenant_classes, _options_generation
    with _options_lock:
        _tenant_classes = None
        _options_generation += 1
        _options_by_scope.clear()


def tenant_classes():
    """The (model_cls, kind) pairs auto_filter applies, rebuilt after any new mapping."""
    global _tenant_classes
    with _options_lock:
        classes, generation = _tenant_classes, _options_generation
    if classes is not None:
        return classes
    classes = _build_tenant_classes()
    with _options_lock:
        # A mapping added while this was building has invalidated it; don't store it.
        if generation == _options_generation:
            _tenant_classes = classes
    return classes


# ----------------------------------------------------------------------------
# Criteria builders for with_loader_criteria().
#
# Each returns a freshly defined, UNCONDITIONAL closure over plain scalar values
# (never a dataclass/dict looked up inside the closure body). SQLAlchemy's lambda
# cache keys on the closure's code object plus its captured values; a closure that
# branches on a mutable value's *shape* at call time (e.g. "if scope.project_id")
# risks serving a stale cached WHERE shape from an earlier call with a different
# branch. Picking one of these fixed-shape functions in auto_filter, instead
# of branching inside a single shared closure, avoids that trap.
# ----------------------------------------------------------------------------


def _org_only_criteria(organization_id):
    def _criteria(cls):
        return cls.organization_id == organization_id

    return _criteria


def _org_or_shared_criteria(organization_id):
    def _criteria(cls):
        return or_(cls.organization_id == organization_id, cls.organization_id.is_(None))

    return _criteria


def _org_and_active_project_criteria(organization_id, project_id):
    def _criteria(cls):
        return and_(
            cls.organization_id == organization_id,
            or_(cls.project_id == project_id, cls.project_id.is_(None)),
        )

    return _criteria


def _org_and_project_criteria(organization_id, project_id):
    # No "OR project_id IS NULL" arm. Postgres keeps it as a BitmapOr even on a NOT NULL
    # column and underestimates the project's rows, then ANDs that bitmap into every
    # per-trace lookup.
    def _criteria(cls):
        return and_(cls.organization_id == organization_id, cls.project_id == project_id)

    return _criteria


def _org_and_null_project_criteria(organization_id):
    def _criteria(cls):
        return and_(
            cls.organization_id == organization_id,
            cls.project_id.is_(None),
        )

    return _criteria


def _build_tenant_options(organization_id, project_id) -> tuple:
    # Project filtering is fail-closed: only reached with an org scope active, so
    # org-less system/bootstrap sessions are never project-filtered.
    #   - project set   -> rows in that project plus org-level (NULL) rows
    #   - project unset -> org-level (NULL) rows only
    # A NOT NULL project_id (PROJECT_REQUIRED) has no org-level rows to add.
    if project_id:
        project_criteria = _org_and_active_project_criteria(organization_id, project_id)
        required_criteria = _org_and_project_criteria(organization_id, project_id)
    else:
        project_criteria = _org_and_null_project_criteria(organization_id)
        required_criteria = project_criteria
    criteria_by_kind = {
        TenantKind.PROJECT: project_criteria,
        TenantKind.PROJECT_REQUIRED: required_criteria,
        TenantKind.ORG: _org_only_criteria(organization_id),
        TenantKind.SHARED: _org_or_shared_criteria(organization_id),
    }
    return tuple(
        with_loader_criteria(model_cls, criteria_by_kind[kind], include_aliases=True)
        for model_cls, kind in tenant_classes()
    )


def _tenant_options(organization_id, project_id) -> tuple:
    """The auto_filter options for one scope, built once and then reused."""
    with _options_lock:
        generation = _options_generation
        key = (generation, organization_id, project_id or None)
        options = _options_by_scope.get(key)
        if options is not None:
            _options_by_scope.move_to_end(key)
            return options
    options = _build_tenant_options(organization_id, project_id)
    with _options_lock:
        if generation == _options_generation:
            _options_by_scope[key] = options
            if len(_options_by_scope) > _OPTIONS_CACHE_SIZE:
                _options_by_scope.popitem(last=False)
    return options


def record_dev_work_items(session, flush_context):
    """What a request made in a group of work (the CLI's checkout headers) becomes the
    group's items."""
    if _kill_switch_active() or not session.info.get(DEV_WORK_INFO_KEY):
        return
    from rhesis.backend.app.services.dev_work.capture import record_new_rows

    scope = _scope_from_session(session)
    record_new_rows(session, scope.organization_id, scope.project_id)


def setup_scope_listeners():
    """
    Register auto-filter and auto-stamp event listeners.

    Called once at import time from models/__init__.py.
    No-ops if already registered, or if RHESIS_DISABLE_SCOPE_LISTENER=1 is set in
    local/development (the switch is ignored on staging and production).
    """
    global _listeners_registered

    if _listeners_registered:
        return

    if _kill_switch_set() and not _kill_switch_active():
        logger.warning(
            "RHESIS_DISABLE_SCOPE_LISTENER is set but ignored outside "
            "local/development; auto-filter and auto-stamp stay active."
        )
    if _kill_switch_active():
        logger.warning(
            "Scope listeners DISABLED via RHESIS_DISABLE_SCOPE_LISTENER. "
            "Auto-filter and auto-stamp are inactive."
        )
        return

    # A class mapped later (EE models) resets the cached set; rebuilt on next statement.
    # instrument_class fires before the class is in registry.mappers, so a rebuild in
    # between can miss it; after_configured runs before the class can be queried.
    event.listen(Mapper, "instrument_class", _invalidate_tenant_classes)
    event.listen(Mapper, "after_configured", _invalidate_tenant_classes)

    # Listener 1: auto_filter - see module docstring for what it covers.
    @event.listens_for(Session, "do_orm_execute")
    def auto_filter(orm_execute_state):
        from rhesis.backend.app.scope import is_tenant_filter_disabled

        if _kill_switch_active():
            return
        if is_tenant_filter_disabled():
            return

        # Deliberately does not skip is_column_load / is_relationship_load to rely on
        # with_loader_criteria's propagation instead: propagation only carries criteria
        # from whatever SELECT loaded the parent, so an object created via
        # session.add()+flush() (an INSERT, not a SELECT) would have its relationships
        # load unfiltered later. Re-attaching every time costs a redundant re-attach on
        # already-covered loads, not a correctness risk.
        scope = _scope_from_session(orm_execute_state.session)
        if scope.organization_id is None:
            if _strict_mode_active():
                _raise_if_unbound(orm_execute_state)
            return

        options = _tenant_options(scope.organization_id, scope.project_id)
        orm_execute_state.statement = orm_execute_state.statement.options(*options)

    # Listener 2: auto_stamp - see module docstring for what it fills in.
    #
    # Uses Session.before_flush rather than the mapper-level before_insert because
    # declarative_base() does not propagate before_insert to subclasses correctly in
    # all SQLAlchemy 2.x configurations; before_flush gives direct access to
    # session.new and fires before the INSERT statements are issued.
    #
    # Base here is models.base.Base (the @as_declarative() one all app models
    # inherit from), not the declarative_base() Base in database.py.
    from rhesis.backend.app.models.base import Base

    @event.listens_for(Session, "before_flush")
    def auto_stamp(session, flush_context, instances):
        if _kill_switch_active():
            return

        # Prefer session.info for async-safe scope access (no ContextVar boundary issues).
        scope = _scope_from_session(session)
        if scope.organization_id is None and scope.user_id is None and scope.project_id is None:
            return  # Fast path: nothing to stamp

        for target in session.new:
            if not isinstance(target, Base):
                continue
            table = getattr(target, "__table__", None)
            if table is None:
                continue
            if table.name in EXEMPT_TABLES:
                continue
            col_names = frozenset(col.name for col in table.columns)

            if "organization_id" in col_names and getattr(target, "organization_id", None) is None:
                target.organization_id = scope.organization_id
            if "user_id" in col_names and getattr(target, "user_id", None) is None:
                target.user_id = scope.user_id
            if "project_id" in col_names and getattr(target, "project_id", None) is None:
                target.project_id = scope.project_id

    # Listener 3: after_flush, so the new rows have their ids.
    event.listen(Session, "after_flush", record_dev_work_items)

    _listeners_registered = True
    logger.info("Scope event listeners registered (auto-filter + auto-stamp)")
