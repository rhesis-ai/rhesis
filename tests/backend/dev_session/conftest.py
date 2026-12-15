import uuid
from contextlib import contextmanager

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import DEV_SESSION_INFO_KEY
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.scope import RequestScope
from tests.backend.fixtures.rls import scope_to_project

SESSIONS = "/dev_sessions/"


@contextmanager
def scoped(test_db, organization_id, user_id, project_id=None):
    """The scope the next requests run in, as get_tenant_db_session binds it."""
    previous = test_db.info.get("_scope")
    test_db.info["_scope"] = RequestScope(
        organization_id=str(organization_id),
        user_id=str(user_id),
        project_id=str(project_id) if project_id else None,
    )
    scope_to_project(test_db, project_id)
    try:
        yield
    finally:
        if previous is None:
            test_db.info.pop("_scope", None)
        else:
            test_db.info["_scope"] = previous


@contextmanager
def under_session(test_db, session_id):
    """Writes on test_db are recorded under the session, as with an X-Rhesis-Session call."""
    test_db.info[DEV_SESSION_INFO_KEY] = str(session_id)
    try:
        yield
    finally:
        test_db.info.pop(DEV_SESSION_INFO_KEY, None)


def unique(name: str) -> str:
    return f"{name}-{uuid.uuid4().hex[:8]}"


def make_project(test_db, organization_id, user_id, name, *, repo=None, member=True):
    project = models.Project(
        name=name,
        organization_id=organization_id,
        user_id=user_id,
        owner_id=user_id,
        is_active=True,
        attributes={"repo": repo} if repo else None,
    )
    test_db.add(project)
    test_db.flush()
    if member:
        test_db.add(
            ProjectMembership(
                project_id=project.id, user_id=user_id, organization_id=organization_id
            )
        )
        test_db.flush()
    return project


@pytest.fixture
def org_scope(test_db, test_organization, authenticated_user_id):
    with scoped(test_db, test_organization.id, authenticated_user_id):
        yield


def start(client, repo_name, remote_url=None, **extra):
    body = {"request": "Test the refund flow of my support agent", "repo": {"name": repo_name}}
    if remote_url:
        body["repo"]["remote_url"] = remote_url
    body.update(extra)
    return client.post(SESSIONS, json=body)


def browser_headers(test_db, user_id) -> dict:
    """What the app's server sends for a person signed in in the browser."""
    from rhesis.backend.app.auth.token_utils import create_session_token

    return {"Authorization": f"Bearer {create_session_token(test_db.get(models.User, user_id))}"}


def approve(client, test_db, user_id, session_id, **overrides):
    """The developer clicks Approve on the page, for the budget and plan it shows."""
    headers = browser_headers(test_db, user_id)
    shown = client.get(f"{SESSIONS}{session_id}/page", headers=headers).json()["approval"]
    body = {"budget_usd": shown["budget_usd"], "plan_fingerprint": shown["plan_fingerprint"]}
    return client.post(
        f"{SESSIONS}{session_id}/approval", json={**body, **overrides}, headers=headers
    )


def propose_and_approve(client, test_db, user_id, session_id, budget_usd=2):
    """The agent proposes the plan and budget; the developer approves it in the browser."""
    proposed = client.patch(
        f"{SESSIONS}{session_id}", json={"budget_usd": budget_usd, "approved": True}
    )
    assert proposed.status_code == 200, proposed.text
    approved = approve(client, test_db, user_id, session_id)
    assert approved.status_code == 200, approved.text
    return approved
