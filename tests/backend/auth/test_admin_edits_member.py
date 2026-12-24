"""PUT /users/{id} by an Admin, with the real session dependency instead of the shared
``client`` fixture."""

import uuid

import pytest
from fastapi.testclient import TestClient

from rhesis.backend.app.auth.token_utils import create_session_token
from rhesis.backend.app.main import app
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.permission_cache import get_permission_cache
from tests.backend.fixtures.rls import scope_session_to_org
from tests.backend.fixtures.test_setup import create_test_organization_and_user

pytest.importorskip("rhesis.backend.ee")


@pytest.mark.integration
def test_an_admin_can_edit_a_colleague(real_commit_test_db):
    from rhesis.backend.ee.rbac.models import OrganizationMember, Role

    db = real_commit_test_db
    tag = uuid.uuid4().hex[:8]
    org, _, _ = create_test_organization_and_user(
        db, f"Admin {tag}", f"owner-{tag}@rhesis-test.com", "Owner"
    )
    org_id = org.id
    db.info["_owned_org_ids"].append(str(org_id))
    scope_session_to_org(db, org_id)
    admin, colleague = (
        User(email=f"{n}-{tag}@rhesis-test.com", name=n, is_active=True, organization_id=org_id)
        for n in ("admin", "colleague")
    )
    db.add_all([admin, colleague])
    db.flush()
    role = db.query(Role).filter_by(name="Admin", is_built_in=True, organization_id=None).one()
    db.add(OrganizationMember(organization_id=org_id, user_id=admin.id, role_id=role.id))
    db.commit()
    get_permission_cache().bust_user(admin.id, org_id)
    headers = {"Authorization": f"Bearer {create_session_token(admin)}"}

    response = TestClient(app).put(
        f"/users/{colleague.id}", json={"name": "Renamed"}, headers=headers
    )

    assert response.status_code == 200, response.text
