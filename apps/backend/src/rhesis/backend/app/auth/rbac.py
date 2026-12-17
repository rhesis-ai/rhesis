"""Authorization PDP — Policy Decision Point.

Every allow/deny decision in the platform flows through :func:`authorize`.
Nothing else in the codebase should contain scattered ownership or role checks;
those belong here (or in a custom :class:`AuthorizationProvider`).

Community tier — :class:`DefaultAuthorizationProvider`:
  - Org owner (``organization.owner_id == principal.user_id``) → allow any
    permission, project-scoped or org-scoped.
  - Project member (``project_membership`` row exists for the given
    ``project_id``) → allow project-scoped permissions.
  - ``role_id`` on ``ProjectMembership`` is intentionally ignored in community
    mode; it is honored by ``PermissionAuthorizationProvider`` in EE Phase 2
    (SP8).
  - Org-scoped permissions (``project_id=None``) require org ownership.
  - Missing organization context → fail-closed (deny).

EE tier — installed at bootstrap via :func:`set_authorization_provider`:
  ``PermissionAuthorizationProvider`` resolves effective roles, checks the
  ``permission`` DB table, and applies custom role overrides (SP8).

Usage in route handlers (before the PEP backstop wires it automatically, SP4)::

    from rhesis.backend.app.auth.rbac import authorize, require_permission

    # Explicit per-route check:
    @router.delete("/{id}")
    def delete_item(
        id: UUID,
        _authz=Depends(require_permission(Permission.TestSet.DELETE)),
        ...
    ): ...

    # Or call authorize() directly from a handler, raising a recorded 403:
    if not authorize(principal, Permission.Organization.UPDATE, project_id=None, db=db):
        raise denial(Permission.Organization.UPDATE, request, current_user, "Not authorized")
"""

from __future__ import annotations

import hashlib
import logging
from typing import TYPE_CHECKING, Optional
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.capabilities import (
    SCOPE_ORGANIZATION,
    SCOPE_PROJECT,
    Permission,
    capability_scope,
    get_all_capabilities,
)
from rhesis.backend.app.auth.principal import (
    Principal,
    resolve_principal_from_request,
)
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.dependencies import get_tenant_db_session
from rhesis.backend.app.services.audit_events import record_denial
from rhesis.backend.app.services.permission_cache import get_permission_cache

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Provider protocol + community implementation
# ---------------------------------------------------------------------------


class AuthorizationProvider:
    """Base authorization provider — subclasses override :meth:`is_authorized`.

    The base class never grants access; it is fail-closed by default.
    Install a replacement via :func:`set_authorization_provider`.
    """

    def is_authorized(
        self,
        principal: Principal,
        permission: "str | Permission",
        *,
        project_id: Optional[UUID],
        db: Session,
    ) -> bool:
        """Return ``True`` iff *principal* holds *permission* in *project_id*.

        Args:
            principal: Resolved caller identity.
            permission: Capability string or :class:`Permission` member,
                e.g. ``Permission.TestSet.READ``.
            project_id: Project scope for project-scoped permissions; ``None``
                for org-scoped permissions (``organization:update``, etc.).
            db: Active tenant-scoped SQLAlchemy session.
        """
        return False

    def get_effective_permissions(
        self,
        principal: Principal,
        *,
        project_id: Optional[UUID],
        db: Session,
    ) -> set[str]:
        """Return every capability *principal* holds in *project_id*.

        Default implementation: check the full catalog one capability at a
        time via :meth:`is_authorized`. Correct for any provider, but O(N) in
        the number of registered capabilities — override with a batch
        resolution (role/membership looked up once) where possible, as
        :class:`DefaultAuthorizationProvider` does.
        """
        return {
            cap
            for cap in get_all_capabilities()
            if self.is_authorized(principal, cap, project_id=project_id, db=db)
        }


def rbac_active_for(organization_id: Optional[UUID], db: Session) -> bool:
    """Return ``True`` iff granular, per-user RBAC is licensed and active for
    *organization_id*. Community is never RBAC-active.

    Single source of truth so callers outside the provider (e.g. token scope
    validation) don't have to re-derive it. Cached (same store/TTL as
    permission decisions) since this runs on every ``authorize()`` call;
    issuing a licence busts it via ``PermissionCache.bust_org_license``.
    """
    from sqlalchemy import text

    from rhesis.backend.app.features import FeatureName, FeatureRegistry
    from rhesis.backend.app.models.organization import Organization
    from rhesis.backend.app.scope import bypass_tenant_filter
    from rhesis.backend.app.services.permission_cache import get_permission_cache

    if organization_id is None:
        return False

    _cache = get_permission_cache()
    cached = _cache.get_rbac_active(organization_id)
    if cached is not None:
        return cached

    # Point the org GUC at the row being checked for the duration of the
    # lookup. bypass_tenant_filter drops the ORM's WHERE clause but not the
    # RLS policy, so under any other scope this org reads as missing -- and
    # "missing" is cached below as "RBAC inactive", which then sticks for
    # every later authorize() call in the process.
    _GUC = "app.current_organization"
    previous = db.execute(text(f"SELECT current_setting('{_GUC}', true)")).scalar()
    try:
        db.execute(
            text(f"SELECT set_config('{_GUC}', :oid, true)"),
            {"oid": str(organization_id)},
        )
        with bypass_tenant_filter():
            org = db.query(Organization).filter_by(id=organization_id).first()
    finally:
        db.execute(
            text(f"SELECT set_config('{_GUC}', :oid, true)"),
            {"oid": previous or ""},
        )
    result = org is not None and FeatureRegistry.is_available(FeatureName.RBAC, org)

    try:
        _cache.set_rbac_active(organization_id, result)
    except Exception as exc:
        logger.warning("rbac_active_for: cache set failed (non-fatal): %s", exc)

    return result


# Capabilities that require org ownership even when no project scope is present.
# Any other capability is accessible to any authenticated org member when
# ``project_id`` is ``None`` (the ORM scope already limits rows to the caller's
# org via ``organization_id`` filtering, so no extra gate is needed).
# EE overrides the whole provider; this set only drives community-tier decisions.
#
# ProjectMember.MANAGE is included here so that managing project membership
# (add/remove members) requires org ownership in the community tier.  When
# a project IS in the ambient scope the DefaultAuthorizationProvider would
# normally allow any project member — but membership management is sensitive
# enough that we restrict it to org owners (and, in EE Phase 2, project admins
# via role_id).  This matches the plan §1.5 "org Owner/project admin" ceiling.
#
# Usage.READ is deliberately NOT here, despite reading as "billing" at first
# glance.  ``GET /usage`` carries consumption against plan limits — counters
# and caps, no money: no price, invoice, payment method or spend figure.  It
# is operational data that tells a member whether their next action will be
# allowed, and quota enforcement blocks *members*, so hiding the reason from
# them only turns a clear 402 into a support ticket.  The plan limits it
# reports are already readable by any member via ungated ``GET /features``,
# and most of the "used" figures are just counts of rows they can already
# list.  When a real billing surface lands (spend, invoices, payment method,
# upgrades) that gets its own permission, and *that* one is owner-only.
_OWNER_ONLY_CAPABILITIES: frozenset[str] = frozenset(
    {
        str(Permission.Organization.UPDATE),
        str(Permission.Member.MANAGE),
        # Inviting and removing members, the route-derived halves of MANAGE.
        str(Permission.Member.CREATE),
        str(Permission.Member.DELETE),
        str(Permission.ProjectMember.MANAGE),
        str(Permission.Role.MANAGE),
        str(Permission.Role.READ),
        str(Permission.SSO.MANAGE),
        str(Permission.ApiClients.MANAGE),
        # The bin spans every project and table in the org, and its rows are
        # beyond the reach of per-project membership checks.
        str(Permission.Recycle.VIEW),
        str(Permission.Recycle.RESTORE),
        str(Permission.Recycle.PURGE),
        # Local-mode platform key: mutating it affects every member's ability
        # to use Rhesis-hosted models, same rationale as SSO.MANAGE above.
        str(Permission.Platform.MANAGE),
        # Who did what across the whole org, including other members.
        str(Permission.AuditLog.READ),
        str(Permission.AuditLog.EXPORT),
        str(Permission.AuditLog.MANAGE),
    }
)


class DefaultAuthorizationProvider(AuthorizationProvider):
    """Community-tier provider.

    Decision tree:
    1. ``principal.organization_id is None`` → deny (no org context).
    2. Caller is the org owner → allow (any permission, any scope).
    3. ``project_id`` given + caller has a ``ProjectMembership`` row → allow.
    4. ``project_id`` given + no membership row → deny.
    5. ``project_id`` is ``None`` + permission in ``_OWNER_ONLY_CAPABILITIES`` → deny
       (admin actions reserved for the org owner).
    6. ``project_id`` is ``None`` + permission NOT in ``_OWNER_ONLY_CAPABILITIES`` → allow
       (any org member may perform standard CRUD; the ORM scope limits rows to their org).

    Whatever 2-6 decide, a token's scopes (``Principal.scopes``) then narrow it, as in the
    EE provider: a scoped ``rh-`` key, an OAuth ``read`` token or a cloud-link key never
    gets more than its scopes, even for the org owner.
    """

    @staticmethod
    def _is_org_owner(principal: Principal, db: Session) -> bool:
        """Is *principal* the owner of their organization? Memoized on ``db.info``
        for the life of the request -- ``authorize()`` and ``effective_permissions()``
        (the latter called up to twice, once per project scope) each call this, so a
        single request can otherwise run this same query 2-3 times. Org ownership
        cannot change mid-request, so this is a pure memo with no invalidation.
        """
        cache = db.info.setdefault("_rbac_is_org_owner_cache", {})
        key = (principal.user_id, principal.organization_id)
        if key in cache:
            return cache[key]

        from rhesis.backend.app.models.organization import Organization

        result = (
            db.query(Organization)
            .filter_by(id=principal.organization_id, owner_id=principal.user_id)
            .first()
            is not None
        )
        cache[key] = result
        return result

    @staticmethod
    def _is_project_member(principal: Principal, project_id: UUID, db: Session) -> bool:
        """Does *principal* have a ``ProjectMembership`` row for *project_id*?
        Memoized on ``db.info`` for the life of the request -- see ``_is_org_owner``.
        """
        cache = db.info.setdefault("_rbac_is_project_member_cache", {})
        key = (principal.user_id, principal.organization_id, project_id)
        if key in cache:
            return cache[key]

        from rhesis.backend.app.models.project_membership import ProjectMembership

        result = (
            db.query(ProjectMembership)
            .filter_by(
                project_id=project_id,
                user_id=principal.user_id,
                organization_id=principal.organization_id,
            )
            .first()
            is not None
        )
        cache[key] = result
        return result

    def is_authorized(
        self,
        principal: Principal,
        permission: str,
        *,
        project_id: Optional[UUID],
        db: Session,
    ) -> bool:
        if not self._allowed_without_scopes(principal, permission, project_id=project_id, db=db):
            return False
        # Token scopes (SP9) narrow every decision, the owner's included, as in the EE
        # provider. Unscoped tokens and interactive sessions carry None and are unaffected.
        if principal.scopes is not None and str(permission) not in principal.scopes:
            logger.debug(
                "authorize: deny — '%s' is outside the token's scopes (principal %s)",
                permission,
                principal.user_id,
            )
            return False
        return True

    def _allowed_without_scopes(
        self,
        principal: Principal,
        permission: str,
        *,
        project_id: Optional[UUID],
        db: Session,
    ) -> bool:
        if principal.organization_id is None:
            logger.debug("authorize: deny — no organization on principal %s", principal.user_id)
            return False

        # 1. Org owner bypass — allowed for every permission.
        if self._is_org_owner(principal, db):
            logger.debug(
                "authorize: allow — org owner %s for org %s",
                principal.user_id,
                principal.organization_id,
            )
            return True

        # 2. Project-scoped permission: require project membership.
        if project_id is not None:
            if self._is_project_member(principal, project_id, db):
                logger.debug(
                    "authorize: allow — project member %s in project %s",
                    principal.user_id,
                    project_id,
                )
                return True
            logger.debug("authorize: deny — not a member of project %s", project_id)
            return False

        # 3. Org-scoped request (no project context).
        #    Owner-only capabilities (org admin, SSO, API clients, etc.) → deny.
        #    All other capabilities → allow (ORM scope filters to the caller's org).
        if str(permission) in _OWNER_ONLY_CAPABILITIES:
            logger.debug(
                "authorize: deny — owner-only capability '%s', principal %s is not owner of org %s",
                permission,
                principal.user_id,
                principal.organization_id,
            )
            return False

        logger.debug(
            "authorize: allow — org member %s for non-owner capability '%s'",
            principal.user_id,
            permission,
        )
        return True

    def get_effective_permissions(
        self,
        principal: Principal,
        *,
        project_id: Optional[UUID],
        db: Session,
    ) -> set[str]:
        """Single-context batch version of :meth:`is_authorized` — not
        scope-aware; see :func:`effective_permissions` for the org/project split.
        Intersected with the token's scopes, as :meth:`is_authorized` is.
        """
        permissions = self._permissions_without_scopes(principal, project_id=project_id, db=db)
        if principal.scopes is not None:
            permissions &= principal.scopes
        return permissions

    def _permissions_without_scopes(
        self, principal: Principal, *, project_id: Optional[UUID], db: Session
    ) -> set[str]:
        if principal.organization_id is None:
            return set()

        if self._is_org_owner(principal, db):
            return set(get_all_capabilities())

        if project_id is not None:
            if self._is_project_member(principal, project_id, db):
                return set(get_all_capabilities())
            return set()

        return {cap for cap in get_all_capabilities() if cap not in _OWNER_ONLY_CAPABILITIES}


# ---------------------------------------------------------------------------
# Registry — mirrors FeatureRegistry; one active provider per process
# ---------------------------------------------------------------------------


class _AuthorizationRegistry:
    """Singleton registry for the active :class:`AuthorizationProvider`.

    Community mode installs :class:`DefaultAuthorizationProvider` by default.
    EE bootstrap (SP8) replaces it via :func:`set_authorization_provider` once
    at startup.
    """

    _provider: AuthorizationProvider = DefaultAuthorizationProvider()

    @classmethod
    def set_authorization_provider(cls, provider: AuthorizationProvider) -> None:
        """Install a new provider. Call once at bootstrap; not thread-safe during the swap."""
        cls._provider = provider

    @classmethod
    def get_authorization_provider(cls) -> AuthorizationProvider:
        """Return the currently active provider."""
        return cls._provider

    @classmethod
    def reset(cls) -> None:
        """Reinstall the default provider. For tests only."""
        cls._provider = DefaultAuthorizationProvider()


# Module-level convenience wrappers (preferred call sites).


def set_authorization_provider(provider: AuthorizationProvider) -> None:
    """Install the active authorization provider (called by EE bootstrap)."""
    _AuthorizationRegistry.set_authorization_provider(provider)


def get_authorization_provider() -> AuthorizationProvider:
    """Return the active authorization provider."""
    return _AuthorizationRegistry.get_authorization_provider()


# ---------------------------------------------------------------------------
# PDP — the single decision point
# ---------------------------------------------------------------------------


def _scope_fingerprint(principal: Principal) -> str:
    """Stable fingerprint of a principal's token scope set for cache keying.

    Returns ``"*"`` when the principal carries no explicit scopes (session
    callers and unscoped tokens, which inherit the owner's full access and
    therefore share a decision).  Otherwise returns a short, order-independent
    hash of the scope set so two differently-scoped tokens never collide on, or
    read, each other's cached decisions.
    """
    if principal.scopes is None:
        return "*"
    canonical = ",".join(sorted(principal.scopes))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def authorize(
    principal: Principal,
    permission: "str | Permission",
    *,
    project_id: Optional[UUID],
    db: Session,
) -> bool:
    """Evaluate whether *principal* holds *permission* in *project_id*.

    This is **the single authorization decision point** for the entire
    platform.  Do not add scattered ownership or role checks elsewhere; direct
    all authorization logic here (or into the active provider).

    Results are cached in Redis DB 5 (plan §1.6) with a 45 s TTL.  The cache
    is keyed by ``(user_id, org_id, project_id, permission)`` — guaranteeing
    no cross-org pollution.  On Redis unavailability the in-process fallback
    handles caching transparently.  Cache entries are busted by
    ``PermissionCache.bust_user`` after membership/role writes.

    Args:
        principal: Resolved caller identity (use :func:`resolve_principal`).
        permission: :class:`Permission` member or raw ``resource:action``
            string, e.g. ``Permission.TestSet.READ`` / ``"test_set:read"``.
        project_id: Target project for project-scoped permissions; ``None`` for
            org-scoped permissions such as ``project:create``.
        db: Active SQLAlchemy session (tenant-scoped from the HTTP request).

    Returns:
        ``True`` if the action is permitted, ``False`` otherwise.  Fail-closed:
        any exception in the provider returns ``False`` and logs the error.
    """
    perm_str = str(permission)

    # --- Token project boundary (deterministic, no DB, never cached) ---
    # A project-scoped token may only act within its own project. Checked here,
    # against the *unnormalized* project_id, before the org-scope normalization
    # below can null it out — otherwise a token minted for project A could reach
    # org-scoped capabilities while the ambient request context is project B
    # (a mismatch this check exists to catch) simply because org-scoped caps get
    # their project_id cleared first. Enforced here in the PDP so the rule holds
    # for every transport (HTTP, WebSocket, future callers), not just the HTTP
    # get_project_context dependency. Org-scoped checks (project_id is None from
    # the start) are intentionally not blocked.
    if (
        principal.token_project_id is not None
        and project_id is not None
        and project_id != principal.token_project_id
    ):
        logger.debug(
            "authorize: deny — token scoped to project %s, request targets project %s",
            principal.token_project_id,
            project_id,
        )
        return False

    # Org-scoped capabilities (sso:manage, role:manage, member:manage, ...) must
    # never be narrowed by an ambient project context. require_permission's
    # auto-injected dependency reads project_id from the request's active
    # project (e.g. an X-Project-Id header), which is meaningful for
    # project-scoped actions but not for org-wide admin actions — a caller
    # whose explicit *project* role is lower than their *org* role would
    # otherwise be incorrectly denied an org-level action while that project
    # happens to be active. Force project_id=None here so the PDP always
    # resolves org-scoped permissions against the org role.
    if project_id is not None and capability_scope(perm_str) == SCOPE_ORGANIZATION:
        project_id = None

    # Cache is keyed on org context; skip entirely when the org is absent
    # (those are always denies — no value in caching them).
    _cache = get_permission_cache() if principal.organization_id is not None else None

    # The cache key must distinguish principals by their token scope set, because
    # the EE provider's decision depends on it (SP9 intersection).  Without this a
    # wide unscoped decision would be served to a narrowly-scoped token.
    _scope_fp = _scope_fingerprint(principal)

    # --- Cache lookup ---
    if _cache is not None:
        cached = _cache.get(
            user_id=principal.user_id,
            org_id=principal.organization_id,
            project_id=project_id,
            permission=perm_str,
            scope_fingerprint=_scope_fp,
        )
        if cached is not None:
            logger.debug(
                "authorize: cache hit for principal %s permission '%s' → %s",
                principal.user_id,
                perm_str,
                cached,
            )
            return cached

    # --- Call the active provider ---
    try:
        result = _AuthorizationRegistry.get_authorization_provider().is_authorized(
            principal, permission, project_id=project_id, db=db
        )
    except Exception:
        logger.exception(
            "authorize: unexpected error evaluating '%s' for principal %s — denying",
            permission,
            principal.user_id,
        )
        return False

    # --- Store result in cache (exceptions are non-fatal) ---
    if _cache is not None:
        try:
            _cache.set(
                user_id=principal.user_id,
                org_id=principal.organization_id,
                project_id=project_id,
                permission=perm_str,
                result=result,
                scope_fingerprint=_scope_fp,
            )
        except Exception as exc:
            logger.warning("authorize: cache set failed (non-fatal): %s", exc)

    return result


# ---------------------------------------------------------------------------
# Object-level authorization — :own qualifier helpers (SP10)
# ---------------------------------------------------------------------------


def authorize_object(
    principal: Principal,
    own_permission: "str | Permission",
    obj: object,
    *,
    project_id: Optional[UUID],
    db: Session,
    owner_attr: str = "user_id",
) -> bool:
    """Evaluate whether *principal* may act on a specific *obj* via an object-level cap.

    Enforces strict ownership semantics: the caller must match the object's owner
    field (``getattr(obj, owner_attr)``) AND hold the qualified capability via the
    active PDP.  Non-owners are **always** denied by this helper — there is no admin
    bypass here.  For unrestricted access to any object, call :func:`authorize`
    directly with the base capability.

    Typical usage in a route handler after fetching the object::

        principal = resolve_principal(current_user)
        project_id = project_id_from_scope(db)
        if not authorize_object(
            principal, Permission.Comment.UPDATE_OWN, db_comment,
            project_id=project_id, db=db,
        ):
            raise HTTPException(403, "Not authorized to update this comment")

    For assignee-based authorization (e.g. tasks)::

        authorize_object(
            principal, Permission.Task.UPDATE_ASSIGNED, db_task,
            project_id=project_id, db=db, owner_attr="assignee_id",
        )

    Args:
        principal: Resolved caller identity (use :func:`resolve_principal`).
        own_permission: The qualified capability, e.g.
            ``Permission.Comment.UPDATE_OWN`` (``"comment:update:own"``) or
            ``Permission.Task.UPDATE_ASSIGNED`` (``"task:update:assigned"``).
        obj: ORM object being acted upon; must expose the attribute named by
            *owner_attr* as the UUID of the object's owner/assignee.
        project_id: Project scope (from :func:`project_id_from_scope`).
        db: Active SQLAlchemy session (tenant-scoped).
        owner_attr: Attribute on *obj* to compare against ``principal.user_id``.
            Defaults to ``"user_id"`` (creator). Pass ``"assignee_id"`` for
            assignee-based checks.

    Returns:
        ``True`` iff the caller matches the object's *owner_attr* field AND the
        PDP grants the capability.
    """
    own_perm_str = str(own_permission)
    obj_user_id = getattr(obj, owner_attr, None)

    if obj_user_id is None or obj_user_id != principal.user_id:
        logger.debug(
            "authorize_object: deny — principal %s does not match object %s (value: %s)",
            principal.user_id,
            owner_attr,
            obj_user_id,
        )
        return False

    return authorize(principal, own_perm_str, project_id=project_id, db=db)


def require_object(
    request: Request,
    user,
    own_permission: "str | Permission",
    obj: object,
    *,
    db: Session,
    detail: str,
    owner_attr: str = "user_id",
) -> None:
    """Raise a recorded 403 unless :func:`authorize_object` lets *user* act on *obj*."""
    principal = resolve_principal_from_request(user, request)
    project_id = project_id_from_scope(db)
    if not authorize_object(
        principal, own_permission, obj, project_id=project_id, db=db, owner_attr=owner_attr
    ):
        raise denial(own_permission, request, user, detail, project_id=project_id)


def denial(
    capability: "str | Permission",
    request: Request,
    user,
    detail: str,
    *,
    project_id: Optional[UUID] = None,
    headers: Optional[dict[str, str]] = None,
) -> HTTPException:
    """Record a permission denial in the audit log and return the 403 to raise."""
    record_denial(str(capability), request.method, user, project_id)
    return HTTPException(status_code=403, detail=detail, headers=headers)


def _get_effective_permissions_safe(
    provider: AuthorizationProvider,
    principal: Principal,
    *,
    project_id: Optional[UUID],
    db: Session,
) -> Optional[set[str]]:
    """Call ``provider.get_effective_permissions``; ``None`` on exception, so callers deny."""
    try:
        return provider.get_effective_permissions(principal, project_id=project_id, db=db)
    except Exception:
        logger.exception(
            "effective_permissions: provider error for principal %s (project=%s) — denying",
            principal.user_id,
            project_id,
        )
        return None


def effective_permissions(
    principal: Principal,
    *,
    project_id: Optional[UUID],
    db: Session,
) -> list[str]:
    """Return every capability *principal* effectively holds in the given scope.

    Delegates to the active provider's ``get_effective_permissions`` instead of
    running the catalog through :func:`authorize` one capability at a time.
    Single implementation behind ``GET /me/permissions`` and the affordances
    resolver.

    A provider resolves one project_id context per call (e.g. EE may return a
    merged role that outranks the plain org role), so when *project_id* is
    given, this calls the provider twice — once at ``project_id=None``, once
    at the ambient *project_id* — and keeps only the org-scoped capabilities
    from the former and project-scoped ones from the latter, per
    :func:`capability_scope`. This mirrors :func:`authorize`'s own org-scope
    normalization; do not collapse it to a single call.

    Also enforces the token-project-boundary rule up front: nothing is
    permitted if *project_id* doesn't match a project-scoped token's own
    ``token_project_id``.

    Fail-closed like :func:`authorize`: a provider exception is logged and
    treated as an empty result rather than propagating into a 500 on
    ``GET /me/permissions`` or any affordance-bearing response.
    """
    if (
        principal.token_project_id is not None
        and project_id is not None
        and project_id != principal.token_project_id
    ):
        return []

    # Cached like authorize(): same 45 s TTL, same key parts, busted by bust_user.
    cache = get_permission_cache() if principal.organization_id is not None else None
    scope_fp = _scope_fingerprint(principal)
    if cache is not None:
        cached = cache.get_effective(
            principal.user_id, principal.organization_id, project_id, scope_fp
        )
        if cached is not None:
            return cached

    result = _resolve_effective_permissions(principal, project_id=project_id, db=db)
    if result is None:
        return []
    if cache is not None:
        try:
            cache.set_effective(
                principal.user_id, principal.organization_id, project_id, result, scope_fp
            )
        except Exception as exc:
            logger.warning("effective_permissions: cache set failed (non-fatal): %s", exc)
    return result


def _resolve_effective_permissions(
    principal: Principal, *, project_id: Optional[UUID], db: Session
) -> Optional[list[str]]:
    """The provider's answer for :func:`effective_permissions`; ``None`` if it failed."""
    provider = _AuthorizationRegistry.get_authorization_provider()
    org_context = _get_effective_permissions_safe(provider, principal, project_id=None, db=db)
    if org_context is None:
        return None
    if project_id is None:
        return sorted(org_context)

    project_context = _get_effective_permissions_safe(
        provider, principal, project_id=project_id, db=db
    )
    if project_context is None:
        return None
    result = {cap for cap in org_context if capability_scope(cap) == SCOPE_ORGANIZATION} | {
        cap for cap in project_context if capability_scope(cap) == SCOPE_PROJECT
    }
    return sorted(result)


def project_id_from_scope(db: Session) -> Optional[UUID]:
    """Return the ambient request's ``project_id`` as a ``UUID``, or ``None``.

    Reads ``db.info['_scope'].project_id`` (a string, written by
    ``get_db_with_tenant_variables``) and coerces it to a ``UUID``.  A missing,
    empty, or malformed value yields ``None`` — i.e. the request is treated as
    org-scoped rather than failing.  Shared by :func:`require_permission` and
    by handlers that call :func:`authorize_object` so both resolve the project
    scope identically.
    """
    scope = db.info.get("_scope")
    project_id = getattr(scope, "project_id", None)
    if project_id is None:
        return None
    if isinstance(project_id, UUID):
        return project_id
    try:
        return UUID(str(project_id))
    except (ValueError, AttributeError):
        return None


def authorization_project_id(request: Request, db: Session) -> Optional[UUID]:
    """Return the project a request's capability check is evaluated against.

    A ``{project_id}`` path parameter names the resource, so it wins over the
    ambient scope from ``X-Project-Id``. The header is the UI's active project and
    legitimately differs from the path (e.g. the team page managing every
    project's members), so a mismatch is not an error. Routes without the path
    parameter use the ambient scope.
    """
    raw = request.path_params.get("project_id")
    if raw is None:
        return project_id_from_scope(db)
    try:
        return UUID(str(raw))
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid project_id: must be a UUID") from None


def enforced_capability_for_route(route: object) -> Optional[str]:
    """Return the capability ``apply_authz_backstop`` enforces on *route*, or ``None``.

    ``None`` for public routes, routes exempt from authz, and unmapped routes.
    """
    from rhesis.backend.app.auth.capabilities import get_capability_for_route
    from rhesis.backend.app.auth.public_routes import AUTHZ_EXEMPT_ROUTES, PUBLIC_ROUTES

    path: str = getattr(route, "path", "") or ""
    if path in PUBLIC_ROUTES:
        return None
    methods: set[str] = getattr(route, "methods", None) or set()
    if any((m, path) in AUTHZ_EXEMPT_ROUTES for m in methods):
        return None
    return get_capability_for_route(route)


# ---------------------------------------------------------------------------
# FastAPI dependency factory — for explicit per-route use (before SP4 PEP)
# ---------------------------------------------------------------------------


def require_permission(capability: "str | Permission"):
    """FastAPI dependency factory that enforces a single capability check.

    Returns a parameterless dependency that:
    1. Resolves the ``Principal`` from the authenticated user.
    2. Resolves the project via :func:`authorization_project_id`: the
       ``{project_id}`` path parameter when the route has one, else the ambient
       request scope (``db.info['_scope']``, written by
       ``get_db_with_tenant_variables``).
    3. Calls :func:`authorize`; raises ``HTTP 403`` on denial.

    Usage (direct annotation before the PEP wires it automatically in SP4)::

        @router.delete("/{id}")
        def delete_item(
            id: UUID,
            _authz=Depends(require_permission("test_set:delete")),
            db: Session = Depends(get_tenant_db_session),
            current_user=Depends(require_current_user_or_token),
        ):
            ...

    The SP4 PEP backstop (``apply_authz_backstop``) injects this dependency on
    every CRUD route automatically so individual handlers don't need it.
    """

    def _dependency(
        request: Request,
        db: Session = Depends(get_tenant_db_session),
        current_user=Depends(require_current_user_or_token),
    ) -> None:
        principal = resolve_principal_from_request(current_user, request)

        project_id = authorization_project_id(request, db)

        if not authorize(principal, capability, project_id=project_id, db=db):
            # SP12: GitHub-style X-Accepted-Permissions header so callers
            # know exactly which capability they are missing.
            raise denial(
                capability,
                request,
                current_user,
                f"Permission denied: {capability}",
                project_id=project_id,
                headers={"X-Accepted-Permissions": str(capability)},
            )

    return _dependency


__all__ = [
    "AuthorizationProvider",
    "DefaultAuthorizationProvider",
    "Permission",
    "authorize",
    "authorization_project_id",
    "authorize_object",
    "denial",
    "enforced_capability_for_route",
    "get_authorization_provider",
    "project_id_from_scope",
    "require_object",
    "require_permission",
    "set_authorization_provider",
]
