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

WORK = "/dev_sessions/"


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
    """Writes on test_db are recorded under the group, as a call with checkout headers is."""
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


def work_headers(repo_name, remote_url=None, checkout_id=None, branch="main"):
    """What the rhesis CLI sends on every call from a checkout."""
    headers = {"X-Rhesis-Repo-Name": repo_name, "X-Rhesis-Branch": branch}
    if checkout_id:
        headers["X-Rhesis-Checkout"] = checkout_id
    if remote_url:
        headers["X-Rhesis-Remote"] = remote_url
    return headers


def resolve_work_on_writes(client) -> None:
    """The test client swaps get_tenant_db_session for the test's session, which skips the
    project resolution that groups a write. Put it back in front, as production runs it."""
    from fastapi import Depends, Request

    from rhesis.backend.app.dependencies import get_project_context, get_tenant_db_session
    from rhesis.backend.app.services.dev_session.scope import bind_dev_session

    overrides = client.app.dependency_overrides
    test_session = overrides.get(get_tenant_db_session)
    if test_session is None or getattr(test_session, "resolves_work", False):
        return

    def with_work(
        request: Request, _project=Depends(get_project_context), db=Depends(test_session)
    ):
        bind_dev_session(db, getattr(request.state, "dev_session_id", None))
        try:
            yield db
        finally:
            db.info.pop(DEV_SESSION_INFO_KEY, None)

    with_work.resolves_work = True
    overrides[get_tenant_db_session] = with_work


def begin(client, repo_name, remote_url=None, checkout_id=None, branch="main", headers=None):
    """A checkout's first write from the rhesis CLI: it finds or makes the project and opens
    the group for this checkout and branch. It creates one empty test set."""
    resolve_work_on_writes(client)
    sent = {**work_headers(repo_name, remote_url, checkout_id, branch), **(headers or {})}
    body = {"name": unique("first"), "test_set_type": "Single-Turn", "tests": []}
    return client.post("/test_sets/bulk", json=body, headers=sent)


def project_of(test_db, repo_name, checkout_id=None, branch="main") -> str:
    """The project of the group a ``begin`` call opened for this repository, checkout and
    branch. A group is visible only inside its project, so each project is tried."""
    from sqlalchemy import func

    from rhesis.backend.app.scope import bypass_tenant_filter
    from tests.backend.fixtures.rls import as_project

    with bypass_tenant_filter():
        project_ids = [str(p.id) for p in test_db.query(models.Project).all()]
    for project_id in project_ids:
        with as_project(test_db, project_id), bypass_tenant_filter():
            group = (
                test_db.query(models.DevSession)
                .filter(
                    func.lower(models.DevSession.repo["name"].astext) == repo_name.lower(),
                    models.DevSession.branch == branch,
                    models.DevSession.repo["checkout_id"].astext.is_not_distinct_from(checkout_id),
                )
                .first()
            )
        if group is not None:
            return project_id
    raise AssertionError(f"no group opened for {repo_name} {checkout_id} {branch}")


def group_of(test_db, organization_id, user_id, project_id, checkout_id=None, branch="main"):
    """The caller's active group for this checkout and branch."""
    from rhesis.backend.app.crud.dev_session import find_active_group

    with scoped(test_db, organization_id, user_id, project_id):
        return find_active_group(test_db, str(user_id), checkout_id, branch)


@pytest.fixture
def project_check_uses_test_db(test_db, monkeypatch):
    """The X-Project-Id and checkout checks open their own session, which can't see
    uncommitted rows."""
    from rhesis.backend.app import dependencies

    @contextmanager
    def _same_session(*_args, **_kwargs):
        # A commit here would release the test's savepoint under the request's own one.
        commit = test_db.commit
        test_db.commit = test_db.flush
        try:
            yield test_db
        finally:
            test_db.commit = commit

    monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _same_session)


@pytest.fixture
def readiness(monkeypatch):
    """A ready instance, so answers don't depend on the test's models."""
    from rhesis.backend.app.services.dev_run import check as check_module

    ready = {"kind": "local", "model_ready": True, "problems": []}
    monkeypatch.setattr(check_module, "instance_readiness", lambda db, user: ready)


@pytest.fixture
def checkout_id():
    """The checkout the ``session`` fixture works from; None for a plain local one."""
    return None


@pytest.fixture
def session(
    authenticated_client,
    org_scope,
    readiness,
    checkout_id,
    project_check_uses_test_db,
    test_db,
    test_organization,
    authenticated_user_id,
):
    """A checkout's work in a new project: its project, environment, headers and group id."""
    from rhesis.environments import checkout_environment

    name = unique("support-agent")
    headers = work_headers(name, checkout_id=checkout_id)
    response = begin(authenticated_client, name, checkout_id=checkout_id)
    assert response.status_code == 200, response.text
    project_id = project_of(test_db, name, checkout_id)
    group = group_of(test_db, test_organization.id, authenticated_user_id, project_id, checkout_id)
    return {
        "project": {"id": project_id},
        "environment": checkout_environment(checkout_id),
        "headers": headers,
        "session_id": str(group.id),
    }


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
    """Two refund tests, created in the session's work."""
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
    response = authenticated_client.post("/test_sets/bulk", json=body, headers=session["headers"])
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
