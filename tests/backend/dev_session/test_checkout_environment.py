"""Each checkout runs in its own environment, so two checkouts of one repo never answer each
other's runs or checks."""

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.models.enums import EndpointConnectionType
from rhesis.backend.app.routers import connector_enrollment as router_module
from rhesis.backend.app.schemas.endpoint import EndpointCreate
from rhesis.backend.app.services.connector.manager import (
    RegistrationRejected,
    _register_scope,
)
from rhesis.backend.app.services.dev_run import start as start_module
from tests.backend.dev_session.conftest import SESSIONS, scoped, unique

pytestmark = pytest.mark.integration

CHECKOUT = "ab12cd34"
ENV = f"local-{CHECKOUT}"


@pytest.fixture(autouse=True)
def project_check_uses_test_db(test_db, monkeypatch):
    """The session checks open their own session, which can't see uncommitted rows."""
    from contextlib import contextmanager

    from rhesis.backend.app import dependencies

    @contextmanager
    def _same_session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _same_session)


@pytest.fixture
def readiness(monkeypatch):
    from rhesis.backend.app.routers import dev_session as dev_session_router
    from rhesis.backend.app.services.dev_run import check as check_module

    ready = {"kind": "local", "model_ready": True}
    monkeypatch.setattr(dev_session_router, "instance_readiness", lambda db, user: ready)
    monkeypatch.setattr(check_module, "instance_readiness", lambda db, user: ready)


def _start(client, checkout_id=CHECKOUT):
    repo = {"name": unique("support-agent")}
    if checkout_id:
        repo["checkout_id"] = checkout_id
    body = {"request": "Test the refund flow", "repo": repo, "budget_usd": 2}
    return client.post(SESSIONS, json=body)


@pytest.fixture
def session(authenticated_client, org_scope, readiness):
    response = _start(authenticated_client)
    assert response.status_code == status.HTTP_200_OK, response.text
    started = response.json()
    approval = {"budget_usd": 2, "approved": True, "developer_reply": "Yes, go ahead."}
    authenticated_client.patch(f"{SESSIONS}{started['session_id']}", json=approval)
    return started


def _endpoint(test_db, session, org_id, user_id, environment):
    project_id = session["project"]["id"]
    with scoped(test_db, org_id, user_id, project_id):
        test_db.add(
            models.Endpoint(
                name="handle",
                connection_type=EndpointConnectionType.SDK.value,
                url="",
                environment=environment,
                project_id=project_id,
                organization_id=org_id,
                user_id=user_id,
                endpoint_metadata={
                    "sdk_connection": {
                        "project_id": project_id,
                        "environment": environment,
                        "function_name": "handle",
                    }
                },
            )
        )
        test_db.flush()


@pytest.fixture
def test_set(authenticated_client, session):
    body = {
        "name": unique("refunds"),
        "test_set_type": "Single-Turn",
        "tests": [
            {
                "prompt": {"content": f"Refund {n}"},
                "requirement": "Refunds once",
                "category": "Functional",
                "topic": "Refunds",
            }
            for n in ("A17", "B2")
        ],
    }
    response = authenticated_client.post(
        "/test_sets/bulk", json=body, headers={"X-Rhesis-Session": session["session_id"]}
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


def _dry_run(client, session, test_set, seen, monkeypatch):
    async def read_agent(project_id, environment):
        seen.append(environment)
        return None

    monkeypatch.setattr(start_module, "read_agent", read_agent)
    body = {"function": "handle", "test_set_id": test_set["id"], "dry_run": True}
    return client.post(f"{SESSIONS}{session['session_id']}/runs", json=body)


class TestSession:
    def test_start_names_the_checkout_environment(self, session):
        assert session["environment"] == ENV

    def test_a_session_without_a_checkout_stays_local(
        self, authenticated_client, org_scope, readiness
    ):
        response = _start(authenticated_client, checkout_id=None)
        assert response.json()["environment"] == "local"

    def test_a_malformed_checkout_id_is_refused(self, authenticated_client, org_scope, readiness):
        response = _start(authenticated_client, checkout_id="Not An Id!")
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class TestRun:
    def test_runs_the_function_this_checkout_registered(
        self,
        authenticated_client,
        session,
        test_set,
        test_db,
        test_organization,
        authenticated_user_id,
        monkeypatch,
    ):
        _endpoint(test_db, session, test_organization.id, authenticated_user_id, ENV)
        seen = []
        response = _dry_run(authenticated_client, session, test_set, seen, monkeypatch)
        assert response.status_code == status.HTTP_200_OK, response.text
        assert seen == [ENV]

    def test_another_checkouts_function_is_not_used(
        self,
        authenticated_client,
        session,
        test_set,
        test_db,
        test_organization,
        authenticated_user_id,
        monkeypatch,
    ):
        # The same function registered from another checkout, or from an older plain-local one.
        _endpoint(test_db, session, test_organization.id, authenticated_user_id, "local-ffff0000")
        _endpoint(test_db, session, test_organization.id, authenticated_user_id, "local")
        response = _dry_run(authenticated_client, session, test_set, [], monkeypatch)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        detail = response.json()["detail"]
        assert f"environment {ENV}" in detail["message"]
        # Says where the function is, so an agent can fix its environment.
        assert "It is registered in local, local-ffff0000" in detail["message"]
        assert f"RHESIS_ENVIRONMENT={ENV}" in detail["fix"]


class TestCheck:
    def test_checks_the_sessions_checkout_environment(
        self,
        authenticated_client,
        session,
        monkeypatch,
        test_db,
        test_organization,
        authenticated_user_id,
    ):
        seen = []

        async def statuses(project_id, envs):
            seen.extend(envs)
            return []

        async def served_names(project_id, env):
            return set(), set()

        async def read_agent(project_id, env):
            return None

        manager = router_module.connection_manager
        monkeypatch.setattr(manager, "environment_statuses", statuses)
        monkeypatch.setattr(manager, "served_names", served_names)
        monkeypatch.setattr(router_module, "read_agent", read_agent)
        project_id = session["project"]["id"]
        # The route reads the session in its project's scope, as production binds it.
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            response = authenticated_client.get(
                "/connector/check", headers={"X-Rhesis-Session": session["session_id"]}
            )
        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert seen == [ENV] and body["environment"] == ENV
        assert f"RHESIS_ENVIRONMENT={ENV}" in body["problems"][0]["fix"]

    def test_an_unknown_environment_is_refused(self, authenticated_client, session):
        response = authenticated_client.get(
            "/connector/check?environment=nowhere",
            headers={"X-Rhesis-Session": session["session_id"]},
        )
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


class _Context:
    token_project_id = "p-1"


@pytest.mark.unit
class TestRegistration:
    def test_a_checkout_environment_registers(self):
        assert _register_scope(_Context(), {"environment": ENV}) == ("p-1", ENV)

    def test_an_unknown_environment_is_rejected(self):
        with pytest.raises(RegistrationRejected):
            _register_scope(_Context(), {"environment": "local-NOT VALID"})

    def test_an_endpoint_may_live_in_a_checkout_environment(self):
        endpoint = EndpointCreate(name="handle", connection_type="SDK", environment=ENV)
        assert endpoint.environment == ENV
        with pytest.raises(ValueError):
            EndpointCreate(name="handle", connection_type="SDK", environment="nowhere")
