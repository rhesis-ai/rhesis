"""Each checkout runs in its own environment, so two checkouts of one repo never answer each
other's runs or checks."""

import uuid

import pytest
from fastapi import status

from rhesis.backend.app.routers import connector_enrollment as router_module
from rhesis.backend.app.schemas.endpoint import EndpointCreate
from rhesis.backend.app.services.connector.manager import (
    RegistrationRejected,
    _register_scope,
)
from rhesis.backend.app.services.dev_run import start as start_module
from rhesis.backend.app.services.dev_session.repo import session_environment
from tests.backend.dev_session.conftest import (
    WORK,
    begin,
    group_of,
    project_of,
    scoped,
    sdk_endpoint,
    unique,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("project_check_uses_test_db")]

CHECKOUT = "ab12cd34"
ENV = f"local-{CHECKOUT}"


def _begin(client, checkout_id=CHECKOUT):
    name = unique("support-agent")
    return name, begin(client, name, checkout_id=checkout_id)


@pytest.fixture
def checkout_id():
    return CHECKOUT


def _start(client, session, test_set, seen, monkeypatch):
    """A run started without a worker; the environments it looked in land in ``seen``."""

    async def read_agent(project_id, environment):
        seen.append(environment)
        return None

    async def served_names(project_id, environment):
        return {"handle"}, set()

    monkeypatch.setattr(start_module, "read_agent", read_agent)
    monkeypatch.setattr(start_module.connection_manager, "served_names", served_names)
    monkeypatch.setattr(
        start_module,
        "execute_test_set_on_endpoint",
        lambda *a, **k: {"test_run_id": uuid.uuid4(), "task_id": "task-1"},
    )
    body = {"function": "handle", "test_set_id": test_set["id"]}
    return client.post(f"{WORK}runs", json=body, headers=session["headers"])


class TestContext:
    def test_the_context_names_the_checkout_environment(self, session):
        assert session["environment"] == ENV

    @pytest.mark.parametrize("sent", [None, "Not An Id!"], ids=["none", "malformed"])
    def test_work_without_a_valid_checkout_stays_local(
        self,
        authenticated_client,
        org_scope,
        readiness,
        test_db,
        test_organization,
        authenticated_user_id,
        sent,
    ):
        name, response = _begin(authenticated_client, checkout_id=sent)
        assert response.status_code == status.HTTP_200_OK, response.text
        project_id = project_of(test_db, name)
        group = group_of(test_db, test_organization.id, authenticated_user_id, project_id)
        assert session_environment(group) == "local"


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
        sdk_endpoint(test_db, session, test_organization.id, authenticated_user_id, ENV)
        seen = []
        response = _start(authenticated_client, session, test_set, seen, monkeypatch)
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
        for environment in ("local-ffff0000", "local"):
            sdk_endpoint(test_db, session, test_organization.id, authenticated_user_id, environment)
        response = _start(authenticated_client, session, test_set, [], monkeypatch)
        assert response.status_code == status.HTTP_404_NOT_FOUND
        detail = response.json()["detail"]
        assert f"environment {ENV}" in detail["message"]
        # Says where the function is, so an agent can fix its environment.
        assert "It is registered in local, local-ffff0000" in detail["message"]
        assert f"registers it in {ENV}" in detail["fix"]


class TestCheck:
    def test_checks_this_checkouts_environment(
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
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            response = authenticated_client.get("/connector/check", headers=session["headers"])
        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert seen == [ENV] and body["environment"] == ENV
        assert "rhesis serve" in body["problems"][0]["fix"]

    def test_an_unknown_environment_is_refused(self, authenticated_client, session):
        response = authenticated_client.get(
            "/connector/check?environment=nowhere", headers=session["headers"]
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
