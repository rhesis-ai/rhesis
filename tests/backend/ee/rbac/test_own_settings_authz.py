"""Everyone saves their own settings and can leave, whatever their role; an API key needs
the capability."""

import uuid

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.auth.token_utils import create_session_token
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.scope import bypass_tenant_filter
from tests.backend.ee.rbac._rbac_helpers import _assign_org_role, _ee_provider_active, _rbac_enabled
from tests.backend.fixtures.test_setup import create_test_organization_and_user

SKIP_SURVEY = {"onboarding": {"profile_survey_pending": False}}


def _make_user(test_db, role_name: str):
    suffix = uuid.uuid4().hex[:8]
    org, user, token = create_test_organization_and_user(
        test_db,
        f"Own settings {role_name} {suffix}",
        f"own_settings_{suffix}@rhesis-test.com",
        f"Own settings {role_name}",
    )
    org.owner_id = None
    user.settings.update({"onboarding": {"profile_survey_pending": True}})
    test_db.flush()
    _assign_org_role(test_db, org.id, user.id, role_name)
    test_db.commit()
    return user, token.token


def _patch(client, bearer: str):
    with _ee_provider_active(), _rbac_enabled():
        return client.patch(
            "/users/settings", json=SKIP_SURVEY, headers={"Authorization": f"Bearer {bearer}"}
        )


@pytest.mark.ee
@pytest.mark.integration
class TestOwnSettings:
    @pytest.mark.parametrize("role", ["Viewer", "Member"])
    def test_a_signed_in_person_saves_their_own(self, client, test_db, role):
        user, _key = _make_user(test_db, role)

        response = _patch(client, create_session_token(user))

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["onboarding"]["profile_survey_pending"] is False

    def test_a_key_needs_the_capability(self, client, test_db):
        _user, key = _make_user(test_db, "Viewer")

        response = _patch(client, key)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert response.headers["X-Accepted-Permissions"] == Permission.Member.UPDATE


def _leave(client, bearer: str):
    with _ee_provider_active(), _rbac_enabled():
        return client.patch(
            "/users/leave-organization", headers={"Authorization": f"Bearer {bearer}"}
        )


@pytest.mark.ee
@pytest.mark.integration
class TestLeaveOrganization:
    @pytest.mark.parametrize("role", ["Viewer", "Member"])
    def test_a_signed_in_person_leaves_with_their_projects(self, client, test_db, role):
        user, _key = _make_user(test_db, role)
        user_id, org_id = user.id, user.organization_id
        project = models.Project(name="Left behind", organization_id=org_id, user_id=user_id)
        test_db.add(project)
        test_db.flush()
        test_db.add(
            ProjectMembership(user_id=user_id, project_id=project.id, organization_id=org_id)
        )
        user.settings.update({"default_project": {"project_id": str(project.id), "name": "x"}})
        test_db.commit()

        response = _leave(client, create_session_token(user))

        assert response.status_code == status.HTTP_200_OK, response.text
        test_db.expire_all()
        with bypass_tenant_filter():
            left = test_db.query(models.User).filter_by(id=user_id).one()
            memberships = test_db.query(ProjectMembership).filter_by(user_id=user_id).count()
        assert left.organization_id is None
        assert left.settings.default_project is None
        assert memberships == 0

    def test_a_key_needs_the_capability(self, client, test_db):
        _user, key = _make_user(test_db, "Viewer")

        assert _leave(client, key).status_code == status.HTTP_403_FORBIDDEN

    @pytest.mark.parametrize("has_others", [True, False])
    def test_the_owner_leaves_only_when_alone(self, client, test_db, has_others):
        owner, _key = _make_user(test_db, "Admin")
        owner_id, org_id = owner.id, owner.organization_id
        test_db.query(models.Organization).filter_by(id=org_id).one().owner_id = owner_id
        if has_others:
            email = f"colleague_{uuid.uuid4().hex[:8]}@rhesis-test.com"
            test_db.add(models.User(email=email, organization_id=org_id, is_active=True))
        test_db.commit()

        response = _leave(client, create_session_token(owner))

        test_db.expire_all()
        with bypass_tenant_filter():
            after = test_db.query(models.User).filter_by(id=owner_id).one()
        if has_others:
            assert response.status_code == status.HTTP_400_BAD_REQUEST
            assert "own this organization" in response.json()["detail"]
            assert after.organization_id == org_id
        else:
            assert response.status_code == status.HTTP_200_OK, response.text
            assert after.organization_id is None
