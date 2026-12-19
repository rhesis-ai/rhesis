"""POST /telemetry/rescore authorizes telemetry:update in the project the body names,
with the EE role provider active (project roles).

The re-score writes to the body's project, which can differ from the active project
(``X-Project-Id``). A Member of P1 who is a Viewer of P2 may re-score P1 with P2 active,
and may not re-score P2 with P1 active.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime

import pytest

from rhesis.backend.app.auth.capabilities import Permission
from rhesis.backend.app.scope import RequestScope
from tests.backend.ee.rbac._rbac_helpers import _assign_org_role, _ee_provider_active
from tests.backend.fixtures.test_setup import (
    create_test_api_token,
    create_test_organization_and_user,
    create_test_user,
)
from tests.backend.security.test_project_scope_confusion import _create_project, _enroll

URL = "/telemetry/rescore"


@pytest.mark.ee
@pytest.mark.integration
@pytest.mark.security
class TestRescoreAuthorizesTheBodyProject:
    @pytest.fixture(autouse=True)
    def _setup(self, test_db, client):
        self.db = test_db
        self.client = client
        suffix = f"{datetime.now():%Y%m%d%H%M%S}_{uuid.uuid4().hex[:8]}"
        org, owner, _ = create_test_organization_and_user(
            test_db, f"Rescore Org {suffix}", f"rescore_owner_{suffix}@rhesis-test.com", "Owner"
        )
        self.org_id = org.id
        self.user = create_test_user(test_db, org.id, f"rescore_user_{suffix}@rhesis-test.com")
        self.token = create_test_api_token(test_db, self.user)
        self.member_of = _create_project(test_db, org.id, owner.id)
        self.viewer_of = _create_project(test_db, org.id, owner.id)
        # A Viewer of the organization, so only a project role grants the update.
        _assign_org_role(test_db, org.id, self.user.id, "Viewer")
        _enroll(test_db, org.id, self.member_of, self.user.id, role="Member")
        _enroll(test_db, org.id, self.viewer_of, self.user.id, role="Viewer")

    @contextmanager
    def _active(self, project_id):
        previous = self.db.info.get("_scope")
        self.db.info["_scope"] = RequestScope(
            organization_id=str(self.org_id),
            user_id=str(self.user.id),
            project_id=str(project_id),
        )
        try:
            yield
        finally:
            self.db.info["_scope"] = previous

    def _rescore(self, body_project, active):
        headers = {
            "Authorization": f"Bearer {self.token.token}",
            "X-Project-Id": str(active),
        }
        with self._active(active), _ee_provider_active():
            return self.client.post(
                URL, headers=headers, json={"project_id": str(body_project), "dry_run": True}
            )

    def test_allowed_in_the_body_project_with_another_active(self):
        response = self._rescore(self.member_of, active=self.viewer_of)

        # Past authorization: no metrics were asked for and the project has none of its own.
        assert response.status_code == 422, response.text
        assert "no trace metrics of its own" in response.json()["detail"]

    def test_refused_in_the_body_project_with_an_allowing_one_active(self):
        response = self._rescore(self.viewer_of, active=self.member_of)

        assert response.status_code == 403, response.text
        assert response.headers.get("X-Accepted-Permissions") == Permission.Telemetry.UPDATE
