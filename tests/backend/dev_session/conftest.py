import json
import uuid
from contextlib import contextmanager

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import DEV_SESSION_INFO_KEY
from rhesis.backend.app.models.enums import EndpointConnectionType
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


def start(client, repo_name, remote_url=None, checkout_id=None, **extra):
    body = {"request": "Test the refund flow of my support agent", "repo": {"name": repo_name}}
    if remote_url:
        body["repo"]["remote_url"] = remote_url
    if checkout_id:
        body["repo"]["checkout_id"] = checkout_id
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


@pytest.fixture
def project_check_uses_test_db(test_db, monkeypatch):
    """The X-Project-Id and session checks open their own session, which can't see
    uncommitted rows."""
    from rhesis.backend.app import dependencies

    @contextmanager
    def _same_session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _same_session)


@pytest.fixture
def readiness(monkeypatch):
    """A ready instance, so answers don't depend on the test's models."""
    from rhesis.backend.app.routers import dev_session as router_module
    from rhesis.backend.app.services.dev_run import check as check_module

    ready = {"kind": "local", "model_ready": True, "problems": []}
    monkeypatch.setattr(router_module, "instance_readiness", lambda db, user: ready)
    monkeypatch.setattr(check_module, "instance_readiness", lambda db, user: ready)


@pytest.fixture
def checkout_id():
    """The checkout the ``session`` fixture starts from; None for a plain local one."""
    return None


@pytest.fixture
def session(
    authenticated_client, org_scope, readiness, test_db, authenticated_user_id, checkout_id
):
    """An approved session with a 2 USD budget, in a new project."""
    response = start(
        authenticated_client, unique("support-agent"), checkout_id=checkout_id, budget_usd=2
    )
    assert response.status_code == 200, response.text
    started = response.json()
    propose_and_approve(authenticated_client, test_db, authenticated_user_id, started["session_id"])
    return started


def sdk_endpoint(test_db, session, organization_id, user_id, environment="local"):
    """A local SDK endpoint for function `handle`, as registration leaves it."""
    project_id = session["project"]["id"]
    with scoped(test_db, organization_id, user_id, project_id):
        endpoint = models.Endpoint(
            name="handle",
            connection_type=EndpointConnectionType.SDK.value,
            url="",
            environment=environment,
            project_id=project_id,
            organization_id=organization_id,
            user_id=user_id,
            endpoint_metadata={
                "sdk_connection": {
                    "project_id": project_id,
                    "environment": environment,
                    "function_name": "handle",
                }
            },
        )
        test_db.add(endpoint)
        test_db.flush()
    return endpoint


@pytest.fixture
def test_set(authenticated_client, session):
    """Two refund tests, created under the session."""
    body = {
        "name": unique("refunds"),
        "test_set_type": "Single-Turn",
        "tests": [
            {
                "prompt": {"content": text},
                "requirement": "Refunds once",
                "category": "Functional",
                "topic": "Refunds",
            }
            for text in ("Refund A17", "Refund B2")
        ],
    }
    response = authenticated_client.post(
        "/test_sets/bulk", json=body, headers={"X-Rhesis-Session": session["session_id"]}
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture(scope="module")
def count():
    """Tokens in a payload as a model reads it."""
    tiktoken = pytest.importorskip("tiktoken")
    try:
        encoding = tiktoken.get_encoding("o200k_base")
    except Exception as error:  # the encoding is downloaded on first use
        pytest.skip(f"o200k_base unavailable: {error}")
    return lambda payload: len(encoding.encode(json.dumps(payload, default=str)))
