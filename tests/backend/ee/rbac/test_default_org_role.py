"""Tests for default org-role assignment on user↔org association (item 0).

Covers the RBAC-activation prerequisite: ``crud.user.create_user`` / onboarding /
re-invite call the core ``on_user_org_assigned`` hook, and the EE handler
(:func:`~rhesis.backend.ee.rbac.default_role.assign_default_org_role`) seeds an
``organization_member`` row so users are not locked out once RBAC is enabled.

Deny-first matrix:
- new invitee (user != owner) → **Member**: allowed on Member endpoints,
  denied on Admin-only ones;
- org creator (user == owner) → **Owner**: allowed everywhere;
- RBAC off / community build → handler still writes the row (dormant until RBAC on);
- idempotent: an existing Owner is never downgraded on re-invite.

Run with:
    cd apps/backend
    uv run pytest ../../tests/backend/ee/rbac/test_default_org_role.py -v
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from rhesis.backend.app.auth.principal import Principal
from rhesis.backend.app.scope import bypass_tenant_filter
from rhesis.backend.ee.rbac.default_role import assign_default_org_role
from rhesis.backend.ee.rbac.models import OrganizationMember, Role
from rhesis.backend.ee.rbac.provider import PermissionAuthorizationProvider
from tests.backend.fixtures.rls import scope_to_org


def _api_request():
    """A request with no app session, as an API key or SDK call makes."""
    from starlette.requests import Request

    return Request({"type": "http", "headers": [], "session": {}})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@contextmanager
def _rbac_on():
    """Force RBAC available for both the handler (FeatureRegistry.is_available)
    and the provider (``_rbac_available``)."""
    with (
        patch(
            "rhesis.backend.app.features.FeatureRegistry.is_available",
            return_value=True,
        ),
        patch.object(PermissionAuthorizationProvider, "_rbac_available", return_value=True),
    ):
        yield


@contextmanager
def _rbac_off():
    """Force RBAC unavailable, overriding ``DefaultLicenseProvider``'s allow-all
    default (RBAC ships dark only when explicitly gated off, e.g. no license)."""
    with (
        patch(
            "rhesis.backend.app.features.FeatureRegistry.is_available",
            return_value=False,
        ),
        patch.object(PermissionAuthorizationProvider, "_rbac_available", return_value=False),
    ):
        yield


def _create_org(db: Session, owner_id: uuid.UUID | None = None) -> uuid.UUID:
    """Create an org. ``owner_id`` is left NULL unless given (the FK requires the
    user to exist first, so creator tests set it via :func:`_set_owner`)."""
    org_id = uuid.uuid4()
    db.execute(
        text("INSERT INTO organization (id, name, is_active) VALUES (:id, :name, true)"),
        {"id": str(org_id), "name": f"TestOrg-{org_id.hex[:8]}"},
    )
    db.flush()
    # Everything created next belongs to this org, and RLS gates both the
    # writes and the read-backs, so scope the session here.
    scope_to_org(db, org_id)
    return org_id


def _create_user(db: Session, org_id: uuid.UUID) -> uuid.UUID:
    user_id = uuid.uuid4()
    db.execute(
        text(
            'INSERT INTO "user" (id, email, organization_id, is_active) '
            "VALUES (:id, :email, :oid, true)"
        ),
        {"id": str(user_id), "email": f"u-{user_id.hex[:8]}@test.example", "oid": str(org_id)},
    )
    db.flush()
    return user_id


def _set_owner(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
    db.execute(
        text("UPDATE organization SET owner_id = :owner WHERE id = :id"),
        {"owner": str(user_id), "id": str(org_id)},
    )
    db.flush()


def _member_row(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> OrganizationMember | None:
    with bypass_tenant_filter():
        return (
            db.query(OrganizationMember).filter_by(organization_id=org_id, user_id=user_id).first()
        )


def _role_name(db: Session, role_id: uuid.UUID) -> str:
    with bypass_tenant_filter():
        return db.query(Role).filter_by(id=role_id).first().name


def _authorized(db: Session, user_id, org_id, permission, project_id=None) -> bool:
    return PermissionAuthorizationProvider().is_authorized(
        Principal(user_id=user_id, organization_id=org_id, kind="session"),
        permission,
        project_id=project_id,
        db=db,
    )


# ---------------------------------------------------------------------------
# Invitee → Member
# ---------------------------------------------------------------------------


@pytest.mark.ee
@pytest.mark.integration
class TestInviteeGetsMember:
    def test_member_row_written(self, test_db: Session):
        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)

        member = _member_row(test_db, org_id, user_id)
        assert member is not None
        assert _role_name(test_db, member.role_id) == "Member"

    def test_member_allowed_on_member_endpoint(self, test_db: Session):
        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)
            # Org-level check (no project context): Member holds this read.
            # Project-scoped enrollment gating is covered by
            # test_sp8_provider.py::TestExplicitEnrollmentRequired.
            assert _authorized(test_db, user_id, org_id, "test_set:read", project_id=None)

    def test_member_denied_on_admin_only_endpoint(self, test_db: Session):
        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)
            # member:manage is org-scoped admin — not in the Member set.
            assert not _authorized(test_db, user_id, org_id, "member:manage", project_id=None)


# ---------------------------------------------------------------------------
# Org creator → Owner
# ---------------------------------------------------------------------------


@pytest.mark.ee
@pytest.mark.integration
class TestCreatorGetsOwner:
    def test_owner_row_written_for_creator(self, test_db: Session):
        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)
        _set_owner(test_db, org_id, user_id)

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)

        member = _member_row(test_db, org_id, user_id)
        assert member is not None
        assert _role_name(test_db, member.role_id) == "Owner"

    def test_owner_allowed_on_admin_only_endpoint(self, test_db: Session):
        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)
        _set_owner(test_db, org_id, user_id)

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)
            assert _authorized(test_db, user_id, org_id, "member:manage", project_id=None)


# ---------------------------------------------------------------------------
# PUT /users/{user_id} seeds the Owner role immediately (regression: the org
# creator must not be locked out of later onboarding calls — invite teammates,
# load-initial-data — that are capability-gated on this same role).
# ---------------------------------------------------------------------------


@pytest.mark.ee
@pytest.mark.integration
class TestUpdateUserSeedsOwnerRoleOnFirstOrgAssignment:
    def test_owner_row_written_when_organization_id_first_set(self, test_db: Session):
        from rhesis.backend.app import schemas
        from rhesis.backend.app.models.user import User
        from rhesis.backend.app.routers.user import update_user

        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)
        _set_owner(test_db, org_id, user_id)

        # Simulate the user's state *before* they are attached to the org: no
        # organization_id yet, matching the onboarding creator flow.
        current_user = test_db.query(User).filter_by(id=user_id).first()
        current_user.organization_id = None
        test_db.flush()

        assert _member_row(test_db, org_id, user_id) is None

        with _rbac_on():
            update_user(
                user_id=user_id,
                user=schemas.UserUpdate(organization_id=org_id),
                request=_api_request(),
                db=test_db,
                current_user=current_user,
            )

        member = _member_row(test_db, org_id, user_id)
        assert member is not None
        assert _role_name(test_db, member.role_id) == "Owner"

    def test_no_op_when_user_already_has_an_organization(self, test_db: Session):
        """Ordinary profile updates (already in an org) must not re-trigger seeding."""
        from rhesis.backend.app import schemas
        from rhesis.backend.app.models.user import User
        from rhesis.backend.app.routers.user import update_user

        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)
        current_user = test_db.query(User).filter_by(id=user_id).first()

        with _rbac_on():
            update_user(
                user_id=user_id,
                user=schemas.UserUpdate(name="New Name"),
                request=_api_request(),
                db=test_db,
                current_user=current_user,
            )

        assert _member_row(test_db, org_id, user_id) is None


# ---------------------------------------------------------------------------
# Security: PUT /users/{user_id} accepts a client-supplied organization_id so
# a fresh onboarding user can attach the org they just created. Without these
# checks, any orgless user could self-assign an arbitrary organization_id and
# — since a self-update returns a freshly minted session token — get
# immediate ambient tenant-scope access to that organization's data. Only the
# org creator attaching to the org they own is legitimate.
# ---------------------------------------------------------------------------


@pytest.mark.ee
@pytest.mark.integration
class TestUpdateUserRejectsIllegitimateOrgAssignment:
    def test_rejects_self_join_to_unowned_organization(self, test_db: Session):
        from fastapi import HTTPException

        from rhesis.backend.app import schemas
        from rhesis.backend.app.models.user import User
        from rhesis.backend.app.routers.user import update_user

        other_org_id = _create_org(test_db)  # owned by someone else (owner_id left NULL)
        user_id = _create_user(test_db, _create_org(test_db))
        current_user = test_db.query(User).filter_by(id=user_id).first()
        current_user.organization_id = None
        test_db.flush()

        with _rbac_on(), pytest.raises(HTTPException) as exc_info:
            update_user(
                user_id=user_id,
                user=schemas.UserUpdate(organization_id=other_org_id),
                request=_api_request(),
                db=test_db,
                current_user=current_user,
            )

        assert exc_info.value.status_code == 403
        assert _member_row(test_db, other_org_id, user_id) is None

    def test_rejects_reassignment_when_already_in_an_organization(self, test_db: Session):
        """A user already in an org cannot switch orgs via this endpoint —
        even to one they legitimately own."""
        from fastapi import HTTPException

        from rhesis.backend.app import schemas
        from rhesis.backend.app.models.user import User
        from rhesis.backend.app.routers.user import update_user

        current_org_id = _create_org(test_db)
        owned_org_id = _create_org(test_db)
        user_id = _create_user(test_db, current_org_id)
        _set_owner(test_db, owned_org_id, user_id)
        current_user = test_db.query(User).filter_by(id=user_id).first()

        with _rbac_on(), pytest.raises(HTTPException) as exc_info:
            update_user(
                user_id=user_id,
                user=schemas.UserUpdate(organization_id=owned_org_id),
                request=_api_request(),
                db=test_db,
                current_user=current_user,
            )

        assert exc_info.value.status_code == 403
        assert _member_row(test_db, owned_org_id, user_id) is None


@pytest.mark.ee
@pytest.mark.integration
class TestUpdateUserAttachWindow:
    """With quotas on, a creator attaches to an owned org only right after creating it."""

    @staticmethod
    def _orgless_owner(db: Session, created_ago: str):
        from rhesis.backend.app.models.user import User

        org_id = _create_org(db)
        user_id = _create_user(db, org_id)
        _set_owner(db, org_id, user_id)
        db.execute(
            text(
                f"UPDATE organization SET created_at = now() - interval '{created_ago}' "
                "WHERE id = :id"
            ),
            {"id": str(org_id)},
        )
        user = db.query(User).filter_by(id=user_id).first()
        user.organization_id = None
        db.flush()
        return org_id, user

    @staticmethod
    def _quotas(monkeypatch, enabled: bool):
        from types import SimpleNamespace

        from rhesis.backend.app.routers import user as user_router

        monkeypatch.setattr(
            user_router,
            "get_application_settings",
            lambda: SimpleNamespace(usage_quotas_enabled=enabled),
        )

    def _attach(self, db, org_id, user):
        from rhesis.backend.app import schemas
        from rhesis.backend.app.routers.user import update_user

        return update_user(
            user_id=user.id,
            user=schemas.UserUpdate(organization_id=org_id),
            request=_api_request(),
            db=db,
            current_user=user,
        )

    def test_rejects_an_owned_org_created_long_ago(self, test_db: Session, monkeypatch):
        from fastapi import HTTPException

        self._quotas(monkeypatch, True)
        org_id, user = self._orgless_owner(test_db, "2 hours")
        with _rbac_on(), pytest.raises(HTTPException) as exc_info:
            self._attach(test_db, org_id, user)
        assert exc_info.value.status_code == 403
        assert _member_row(test_db, org_id, user.id) is None

    def test_allows_an_owned_org_just_created(self, test_db: Session, monkeypatch):
        self._quotas(monkeypatch, True)
        org_id, user = self._orgless_owner(test_db, "5 minutes")
        with _rbac_on():
            self._attach(test_db, org_id, user)
        assert _member_row(test_db, org_id, user.id) is not None

    def test_no_window_without_quotas(self, test_db: Session, monkeypatch):
        self._quotas(monkeypatch, False)
        org_id, user = self._orgless_owner(test_db, "30 days")
        with _rbac_on():
            self._attach(test_db, org_id, user)
        assert _member_row(test_db, org_id, user.id) is not None


# ---------------------------------------------------------------------------
# Full onboarding HTTP sequence under RBAC (SP4-style backstop proof): a fresh,
# orgless user must be able to attach their org, invite a teammate, and load
# initial data — the exact sequence the frontend onboarding wizard drives —
# without ever hitting a 403 from the capability gate.
# ---------------------------------------------------------------------------


def _auth(token) -> dict:
    return {"Authorization": f"Bearer {token.token}"}


@pytest.mark.ee
@pytest.mark.integration
class TestOnboardingHttpSequenceUnderRbac:
    def test_creator_completes_onboarding_without_403(self, client, test_db: Session):
        from tests.backend.fixtures.test_setup import (
            create_test_api_token,
            create_test_organization,
            create_test_user,
        )

        from ._rbac_helpers import _ee_provider_active

        # Fresh org creator, mid-signup: no organization yet — mirrors the
        # real onboarding state before PUT /users/{user_id} attaches the org.
        org = create_test_organization(test_db, f"Onboarding Org {uuid.uuid4().hex[:8]}")
        # RLS gates the owner_id UPDATE below and the HTTP steps that follow,
        # so point the session (and the handler sessions that copy its info)
        # at the new org.
        scope_to_org(test_db, org.id)
        user = create_test_user(
            test_db,
            organization_id=None,
            email=f"creator-{uuid.uuid4().hex[:8]}@rhesis-test.com",
            name="Org Creator",
        )
        org.owner_id = user.id
        token = create_test_api_token(test_db, user)
        test_db.commit()

        with (
            _ee_provider_active(),
            patch(
                "rhesis.backend.app.routers.user.validate_and_normalize_email",
                side_effect=lambda email, **_: email,
            ),
        ):
            # Step 1: attach the newly created org to its creator (seeds Owner).
            attach_resp = client.put(
                f"/users/{user.id}",
                json={"organization_id": str(org.id)},
                headers=_auth(token),
            )
            assert attach_resp.status_code == 200, attach_resp.text
            # Auth resolves the bearer token on its own connection; the update
            # above must be committed before the next request or it looks
            # orgless there too.
            test_db.commit()

            # Step 2: invite a teammate — would 403 pre-fix, Owner role not
            # seeded until the (now unreachable) load-initial-data call.
            invite_resp = client.post(
                "/users/",
                json={
                    "email": f"invitee-{uuid.uuid4().hex[:8]}@rhesis-test.com",
                    "organization_id": str(org.id),
                    "is_active": True,
                    "send_invite": False,
                },
                headers=_auth(token),
            )
            assert invite_resp.status_code == 200, (
                f"Inviting a teammate during onboarding was wrongly denied: "
                f"{invite_resp.status_code} {invite_resp.text}"
            )
            test_db.commit()

            # Step 3: load initial data — the call that originally reported
            # "Unauthorized" in production.
            load_resp = client.post(
                f"/organizations/{org.id}/load-initial-data",
                headers=_auth(token),
            )
            assert load_resp.status_code == 200, (
                f"load-initial-data was wrongly denied: {load_resp.status_code} {load_resp.text}"
            )
            assert load_resp.json().get("status") == "success", load_resp.text


# ---------------------------------------------------------------------------
# RBAC off / idempotency
# ---------------------------------------------------------------------------


@pytest.mark.ee
@pytest.mark.integration
class TestNoOpAndIdempotency:
    def test_writes_row_even_when_rbac_off(self, test_db: Session):
        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)

        with _rbac_off():
            assign_default_org_role(test_db, user_id, org_id)

        member = _member_row(test_db, org_id, user_id)
        assert member is not None
        assert _role_name(test_db, member.role_id) == "Member"

    def test_creator_gets_owner_even_when_rbac_off(self, test_db: Session):
        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)
        _set_owner(test_db, org_id, user_id)

        with _rbac_off():
            assign_default_org_role(test_db, user_id, org_id)

        member = _member_row(test_db, org_id, user_id)
        assert member is not None
        assert _role_name(test_db, member.role_id) == "Owner"

    def test_existing_owner_not_downgraded(self, test_db: Session):
        """Re-invite of an existing Owner must keep Owner, not reset to Member."""
        org_id = _create_org(test_db)  # owner_id left NULL → user is not the creator
        user_id = _create_user(test_db, org_id)

        with bypass_tenant_filter():
            owner_role = test_db.query(Role).filter_by(name="Owner", is_built_in=True).first()
        test_db.add(
            OrganizationMember(organization_id=org_id, user_id=user_id, role_id=owner_role.id)
        )
        test_db.flush()

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)

        member = _member_row(test_db, org_id, user_id)
        assert _role_name(test_db, member.role_id) == "Owner"

    def test_seeds_null_project_membership_roles_from_org_role(self, test_db: Session):
        from sqlalchemy import text

        from rhesis.backend.app.models.project_membership import ProjectMembership
        from tests.backend.ee.rbac._rbac_helpers import _create_project

        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)
        project_id = _create_project(test_db, org_id)
        test_db.execute(
            text(
                "INSERT INTO project_membership "
                "(id, project_id, user_id, organization_id, role_id) "
                "VALUES (gen_random_uuid(), :pid, :uid, :oid, NULL)"
            ),
            {"pid": str(project_id), "uid": str(user_id), "oid": str(org_id)},
        )
        test_db.flush()

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)

        with bypass_tenant_filter():
            pm = (
                test_db.query(ProjectMembership)
                .filter_by(project_id=project_id, user_id=user_id)
                .first()
            )
        member = _member_row(test_db, org_id, user_id)
        assert pm is not None
        assert pm.role_id == member.role_id
        assert _role_name(test_db, pm.role_id) == "Member"

    def test_existing_org_member_syncs_null_project_roles(self, test_db: Session):
        from sqlalchemy import text

        from rhesis.backend.app.models.project_membership import ProjectMembership
        from tests.backend.ee.rbac._rbac_helpers import _create_project

        org_id = _create_org(test_db)
        user_id = _create_user(test_db, org_id)
        project_id = _create_project(test_db, org_id)
        with bypass_tenant_filter():
            owner_role = test_db.query(Role).filter_by(name="Owner", is_built_in=True).first()
        test_db.add(
            OrganizationMember(organization_id=org_id, user_id=user_id, role_id=owner_role.id)
        )
        test_db.execute(
            text(
                "INSERT INTO project_membership "
                "(id, project_id, user_id, organization_id, role_id) "
                "VALUES (gen_random_uuid(), :pid, :uid, :oid, NULL)"
            ),
            {"pid": str(project_id), "uid": str(user_id), "oid": str(org_id)},
        )
        test_db.flush()

        with _rbac_on():
            assign_default_org_role(test_db, user_id, org_id)

        with bypass_tenant_filter():
            pm = (
                test_db.query(ProjectMembership)
                .filter_by(project_id=project_id, user_id=user_id)
                .first()
            )
        assert pm is not None
        assert pm.role_id == owner_role.id


# ---------------------------------------------------------------------------
# Core hook dispatch — community build (no handler) no-ops
# ---------------------------------------------------------------------------


@pytest.mark.ee
class TestCoreHookDispatch:
    def test_no_handler_is_noop(self):
        from rhesis.backend.app.auth import org_membership_hook as hook

        saved = list(hook._handlers)
        try:
            hook.reset_org_membership_handlers()
            # No handler registered → must not raise, must not need a usable db.
            hook.on_user_org_assigned(db=None, user_id=uuid.uuid4(), organization_id=uuid.uuid4())
        finally:
            hook._handlers[:] = saved

    def test_falsy_org_is_noop(self):
        from rhesis.backend.app.auth import org_membership_hook as hook

        called = []
        saved = list(hook._handlers)
        hook.register_org_membership_handler(lambda db, u, o: called.append((u, o)))
        try:
            hook.on_user_org_assigned(db=None, user_id=uuid.uuid4(), organization_id=None)
            assert called == []
        finally:
            # Restore, not reset: clearing drops the real default-role handler, and
            # every user created later in this process then gets no role.
            hook._handlers[:] = saved
