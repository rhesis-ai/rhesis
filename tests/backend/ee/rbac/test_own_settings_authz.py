"""Everyone saves their own settings, whatever their role; an API key needs the capability."""

import uuid

import pytest
from fastapi import status

from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.auth.token_utils import create_session_token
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
