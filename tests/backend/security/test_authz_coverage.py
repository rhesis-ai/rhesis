"""PEP coverage / drift guard — SP4.

Every registered ``APIRoute`` must satisfy one of the following conditions:

1. Its path is in :data:`~rhesis.backend.app.auth.public_routes.PUBLIC_ROUTES`
   (no authentication required, so no authorisation check is needed either).
2. Its ``(HTTP_METHOD, path)`` pair is in
   :data:`~rhesis.backend.app.auth.public_routes.AUTHZ_EXEMPT_ROUTES`
   (authenticated but deliberately exempt from the permission check — e.g.
   onboarding, bootstrap endpoints).
3. Its path is in the capability deriver's skip list (``/``, ``/health``,
   ``/ready``, ``/docs``, ``/openapi.json``, ``/redoc`` — system /
   infrastructure routes).
4. :func:`~rhesis.backend.app.auth.capabilities.get_capability_for_route`
   returns a non-``None`` capability string (so ``apply_authz_backstop`` will
   inject ``require_permission``).

Any route that falls through all four conditions is *unmapped* — it has no
permission check and is not consciously exempt.  This test fails the build so
that unmapped routes are caught at PR time rather than in production.

Additionally, this test asserts that the retired ``ResourcePermission`` class
and ``@check_resource_permission`` decorator are no longer importable, so they
cannot creep back.
"""

from __future__ import annotations

import importlib
import uuid

import pytest
from fastapi.routing import APIRoute

from rhesis.backend.app.auth.capabilities import (
    _DERIVER_SKIP_PATHS,
    Permission,
    get_capability_for_route,
)
from rhesis.backend.app.auth.public_routes import AUTHZ_EXEMPT_ROUTES, PUBLIC_ROUTES
from rhesis.backend.app.main import app


# ---------------------------------------------------------------------------
# Drift guard: every route must be mapped or explicitly exempted
# ---------------------------------------------------------------------------


@pytest.mark.security
class TestAuthzCoverage:
    """PEP coverage guard — fails if any route slips through without a capability."""

    def test_every_route_is_mapped_or_exempt(self):
        """Every HTTP route must have a capability or be in an exempt list.

        Failure message lists the offending routes and explains how to fix them:
        - Add ``resource=`` to the enclosing ``RhesisRouter`` (standard CRUD), or
        - Add ``**capability(Permission.X.Y)`` to the route decorator (non-CRUD), or
        - Add ``(METHOD, path)`` to ``AUTHZ_EXEMPT_ROUTES`` with a justification.
        """
        unmapped: list[str] = []

        for route in app.router.routes:
            if not isinstance(route, APIRoute):
                continue
            path: str = route.path
            methods: set[str] = route.methods or set()

            # Skip: no authentication required
            if path in PUBLIC_ROUTES:
                continue

            # Skip: authenticated but authz-exempt for this verb
            if any((m, path) in AUTHZ_EXEMPT_ROUTES for m in methods):
                continue

            # Skip: infrastructure / system routes in the deriver skip-list
            if path in _DERIVER_SKIP_PATHS:
                continue

            cap = get_capability_for_route(route)
            if cap is None:
                unmapped.append(f"{sorted(methods)}: {path}")

        assert not unmapped, (
            f"\n{len(unmapped)} route(s) have no capability mapping and are not in "
            "PUBLIC_ROUTES or AUTHZ_EXEMPT_ROUTES:\n\n"
            + "\n".join(f"  {r}" for r in sorted(unmapped))
            + "\n\nFix options:\n"
            "  1. Standard CRUD route: ensure the enclosing router is a RhesisRouter "
            "with resource= set.\n"
            "  2. Non-CRUD route: add **capability(Permission.X.Y) to the decorator.\n"
            "  3. Legitimately exempt: add (METHOD, path) to AUTHZ_EXEMPT_ROUTES in "
            "auth/public_routes.py with a comment explaining why."
        )

    def test_all_exemptions_reference_real_routes(self):
        """Every entry in AUTHZ_EXEMPT_ROUTES must correspond to a real registered route.

        Stale entries indicate that a route was renamed or deleted without updating
        the allowlist, which silently widens the exempt surface.
        """
        registered: set[tuple[str, str]] = set()
        for route in app.router.routes:
            if not isinstance(route, APIRoute):
                continue
            for method in route.methods or set():
                registered.add((method, route.path))

        stale = [
            f"{m} {p}" for m, p in sorted(AUTHZ_EXEMPT_ROUTES) if (m, p) not in registered
        ]
        assert not stale, (
            f"AUTHZ_EXEMPT_ROUTES contains entries that don't match any registered route "
            f"(remove or update them):\n" + "\n".join(f"  {s}" for s in stale)
        )


@pytest.mark.security
def test_every_tuning_write_needs_metric_update():
    """The UI gates every tuning action on ``metric:update``, so each write must too.

    POST and DELETE otherwise default to ``metric:create`` and ``metric:delete`` (#3118).
    """
    writes = {
        (method, route.path): get_capability_for_route(route)
        for route in app.router.routes
        if isinstance(route, APIRoute)
        and ("/tuning/" in route.path or route.path.endswith("/tuning-case"))
        for method in route.methods - {"GET", "HEAD"}
    }

    assert ("POST", "/metrics/{metric_id}/tuning/cases") in writes
    assert ("DELETE", "/metrics/{metric_id}/tuning/cases/{case_id}") in writes
    assert ("POST", "/annotations/{annotation_id}/tuning-case") in writes
    wrong = {route: cap for route, cap in writes.items() if cap != Permission.Metric.UPDATE}
    assert not wrong


# ---------------------------------------------------------------------------
# Path-project guard: {project_id} routes authorize against the path project
# ---------------------------------------------------------------------------


def _project_path_routes() -> list[tuple[APIRoute, str]]:
    from rhesis.backend.app.auth.rbac import enforced_capability_for_route

    found = []
    for route in app.router.routes:
        if not isinstance(route, APIRoute):
            continue
        if "project_id" not in {p.name for p in route.dependant.path_params}:
            continue
        cap = enforced_capability_for_route(route)
        if cap is not None:
            found.append((route, cap))
    return found


def _backstop_dependency(route: APIRoute):
    for sub in route.dependant.dependencies:
        call = getattr(sub, "call", None)
        if getattr(call, "__qualname__", "") == "require_permission.<locals>._dependency":
            return call
    return None


@pytest.mark.security
class TestPathProjectAuthorization:
    """The backstop on every ``{project_id}`` route evaluates the capability on the
    path project, not on the ambient ``X-Project-Id`` scope."""

    def test_member_routes_are_covered(self):
        paths = {(m, r.path) for r, _ in _project_path_routes() for m in r.methods}
        for expected in [
            ("GET", "/projects/{project_id}/members"),
            ("POST", "/projects/{project_id}/members"),
            ("DELETE", "/projects/{project_id}/members/{user_id}"),
            ("POST", "/projects/{project_id}/experiments"),
        ]:
            assert expected in paths

    @pytest.mark.parametrize(
        "route,cap",
        _project_path_routes(),
        ids=lambda v: f"{sorted(v.methods)} {v.path}" if isinstance(v, APIRoute) else v,
    )
    def test_capability_is_evaluated_on_path_project(self, route, cap):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch

        from rhesis.backend.app.auth import rbac
        from rhesis.backend.app.scope import RequestScope

        dependency = _backstop_dependency(route)
        assert dependency is not None, f"no backstop on {route.path}"

        path_project, header_project = uuid.uuid4(), uuid.uuid4()
        request = SimpleNamespace(
            path_params={"project_id": str(path_project)},
            method=sorted(route.methods)[0],
            state=SimpleNamespace(),
        )
        db = SimpleNamespace(info={"_scope": RequestScope(project_id=str(header_project))})
        seen: list = []

        def fake_authorize(principal, permission, *, project_id, db):
            seen.append((str(permission), project_id))
            return True

        with (
            patch.object(rbac, "resolve_principal_from_request", return_value=MagicMock()),
            patch.object(rbac, "authorize", side_effect=fake_authorize),
        ):
            dependency(request=request, db=db, current_user=MagicMock())

        assert seen == [(cap, path_project)]


# ---------------------------------------------------------------------------
# Retirement guard: ResourcePermission and @check_resource_permission must be gone
# ---------------------------------------------------------------------------


@pytest.mark.security
class TestRetiredResourcePermission:
    """Asserts that the retired ResourcePermission machinery is fully removed."""

    def test_resource_permission_module_is_gone(self):
        """auth.permissions must not export ResourcePermission.

        The module itself may still exist as a tombstone but the class must be absent.
        Importing should either raise ImportError (module deleted) or the class should
        not be an attribute.
        """
        try:
            perms = importlib.import_module("rhesis.backend.app.auth.permissions")
            assert not hasattr(perms, "ResourcePermission"), (
                "ResourcePermission still lives in auth.permissions — retire it by "
                "deleting the class (the PEP backstop now enforces all permissions)."
            )
        except ImportError:
            pass  # Module deleted — ideal outcome.

    def test_check_resource_permission_decorator_is_gone(self):
        """auth.decorators.check_resource_permission must not be importable.

        The decorator was the call site for ResourcePermission on test_set routes;
        its removal confirms the migration to the PEP backstop is complete.
        """
        try:
            decs = importlib.import_module("rhesis.backend.app.auth.decorators")
            assert not hasattr(decs, "check_resource_permission"), (
                "check_resource_permission still lives in auth.decorators — remove it "
                "(the PEP backstop now enforces all permissions)."
            )
        except ImportError:
            pass  # Module deleted — ideal outcome.

    def test_test_set_router_does_not_import_retired_symbols(self):
        """test_set.py must not import check_resource_permission or ResourceAction.

        This verifies the migration is complete at the import level — a stale import
        that doesn't cause a NameError at runtime would otherwise go unnoticed.
        """
        import inspect

        from rhesis.backend.app.routers import test_set as ts_module

        source = inspect.getsource(ts_module)
        assert "check_resource_permission" not in source, (
            "test_set.py still references check_resource_permission — remove the decorator "
            "and its import."
        )
        assert "from rhesis.backend.app.auth.permissions import" not in source, (
            "test_set.py still imports from auth.permissions — remove the import."
        )
