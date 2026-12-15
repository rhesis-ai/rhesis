"""check_agent, run_agent and get_run_summary (contract sections 6, 7 and 9.4)."""

import uuid

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import CheckProblem, RunOrigin, RunWarning
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.models.enums import EndpointConnectionType
from rhesis.backend.app.services.dev_run import check as check_module
from rhesis.backend.app.services.dev_run import code_version as code_module
from rhesis.backend.app.services.dev_run import start as start_module
from rhesis.backend.app.services.dev_run.code_version import fingerprint, upsert_code_version
from rhesis.backend.app.services.dev_run.origin import DEV_RUN_KEY, stamp_dev_run
from rhesis.backend.app.services.test_set import run_repeats
from tests.backend.dev_session.conftest import (
    SESSIONS,
    propose_and_approve,
    scoped,
    start,
    unique,
)

pytestmark = pytest.mark.integration

CODE = {
    "repo_root_name": "support-agent",
    "git_sha": "4f2c1a9e" + "0" * 32,
    "branch": "fix/refunds",
    "remote_key": "github.com/acme/support-agent",
    "dirty": True,
    "dirty_files": [
        {"path": "prompts/support.md", "status": "modified", "sha256": "a" * 64},
        {"path": "app/tools.py", "status": "modified", "sha256": "b" * 64},
    ],
    "dirty_files_truncated": False,
    "on_main": False,
    "error": None,
}


@pytest.fixture(autouse=True)
def project_check_uses_test_db(test_db, monkeypatch):
    """The X-Project-Id and session checks open their own session, which can't see
    uncommitted rows."""
    from contextlib import contextmanager

    from rhesis.backend.app import dependencies

    @contextmanager
    def _same_session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr(dependencies, "get_db_with_tenant_variables", _same_session)


@pytest.fixture
def readiness(monkeypatch):
    from rhesis.backend.app.routers import dev_session as router_module

    ready = {"kind": "local", "model_ready": True}
    monkeypatch.setattr(router_module, "instance_readiness", lambda db, user: ready)
    monkeypatch.setattr(check_module, "instance_readiness", lambda db, user: ready)


@pytest.fixture
def session(authenticated_client, org_scope, readiness, test_db, authenticated_user_id):
    response = start(authenticated_client, unique("support-agent"), budget_usd=2)
    assert response.status_code == status.HTTP_200_OK, response.text
    started = response.json()
    propose_and_approve(authenticated_client, test_db, authenticated_user_id, started["session_id"])
    return started


@pytest.fixture
def agent(test_db, session, authenticated_user_id, test_organization):
    """A local SDK endpoint for function `handle`, as registration leaves it."""
    project_id = session["project"]["id"]
    with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
        endpoint = models.Endpoint(
            name="handle",
            connection_type=EndpointConnectionType.SDK.value,
            url="",
            environment="local",
            project_id=project_id,
            organization_id=test_organization.id,
            user_id=authenticated_user_id,
            endpoint_metadata={
                "sdk_connection": {
                    "project_id": project_id,
                    "environment": "local",
                    "function_name": "handle",
                }
            },
        )
        test_db.add(endpoint)
        test_db.flush()
    return endpoint


@pytest.fixture
def test_set(authenticated_client, session):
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
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


def _connected(monkeypatch, served=("handle",), code=CODE, probes=(), served_probes=None):
    async def served_names(project_id, environment):
        return set(served), set()

    async def probes_served(project_id, environment):
        return {p["name"] for p in probes} if served_probes is None else set(served_probes)

    async def read_agent(project_id, environment):
        if not served:
            return None
        return {"sdk_version": "0.24.0", "code": code, "probes": list(probes)}

    monkeypatch.setattr(start_module.connection_manager, "served_names", served_names)
    monkeypatch.setattr(start_module.connection_manager, "served_probes", probes_served)
    monkeypatch.setattr(start_module, "read_agent", read_agent)


REFUNDS = {"name": "refunds", "description": "Refunds per order", "partitioned": False}
EMAILS = {"name": "emails", "description": "", "partitioned": True}


def _run(client, session, **body):
    payload = {"function": "handle", "repeats": 2, **body}
    return client.post(f"{SESSIONS}{session['session_id']}/runs", json=payload)


class TestRunAgent:
    def test_dry_run_states_cost_and_time_without_running(
        self, authenticated_client, session, agent, test_set, test_db
    ):
        response = _run(authenticated_client, session, test_set_id=test_set["id"], dry_run=True)

        assert response.status_code == status.HTTP_200_OK, response.text
        estimate = response.json()
        assert estimate["dry_run"] is True
        assert (estimate["tests"], estimate["repeats"], estimate["conversations"]) == (2, 2, 4)
        assert estimate["basis"] == "no earlier run"
        assert estimate["cost_usd"]["agent"] is None
        assert estimate["minutes"]["low"] <= estimate["minutes"]["high"]
        assert estimate["budget"]["limit_usd"] == 2.0
        # Two tests can never show a change in a comparison, so it says so before the run.
        assert estimate["note"].startswith("With 2 tests, comparing this run")
        assert (
            not test_db.query(models.TestRun).filter_by(dev_session_id=session["session_id"]).all()
        )

    def test_unknown_function_names_the_fix(self, authenticated_client, session, agent, test_set):
        response = _run(authenticated_client, session, test_set_id=test_set["id"], function="other")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        detail = response.json()["detail"]
        assert detail["code"] == "function_not_found"
        assert "Registered: handle" in detail["message"]
        assert "@endpoint" in detail["fix"]

    def test_over_max_cost_is_refused(self, authenticated_client, session, agent, test_set):
        response = _run(
            authenticated_client, session, test_set_id=test_set["id"], max_cost_usd=0.000001
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        assert response.json()["detail"]["code"] == "over_budget"

    def test_over_budget_is_refused_and_logged(
        self,
        authenticated_client,
        session,
        agent,
        test_set,
        test_db,
        monkeypatch,
        test_organization,
        authenticated_user_id,
    ):
        from rhesis.backend.app.services.dev_run import estimate as estimate_module

        monkeypatch.setattr(estimate_module, "session_spent", lambda db, s: 1.9999)
        monkeypatch.setattr(
            estimate_module,
            "rhesis_cost",
            lambda db, user, shape: estimate_module.Range(low=0.5, high=1.0),
        )
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        detail = response.json()["detail"]
        assert detail["needed_usd"] == 1.0 and detail["left_usd"] == pytest.approx(0.0001)
        with scoped(test_db, test_organization.id, authenticated_user_id, session["project"]["id"]):
            kinds = [
                e.kind
                for e in test_db.query(models.DevSessionEvent).filter_by(
                    dev_session_id=session["session_id"]
                )
            ]
        assert "budget_stop" in kinds

    def test_waits_for_the_developers_click_after_a_budget_raise(
        self, authenticated_client, session, agent, test_set
    ):
        # The agent's own approved=true is only a proposal; the earlier click covered 2 USD.
        sid = session["session_id"]
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 4, "approved": True})
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_409_CONFLICT, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "not_approved"
        assert detail["approve_url"].endswith(f"/sessions/{sid}?approve=1")

    def test_not_connected_is_refused(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, served=())
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_409_CONFLICT, response.text
        assert response.json()["detail"]["code"] == "not_connected"

    def test_starts_a_local_run_with_repeats_and_its_code(
        self,
        authenticated_client,
        session,
        agent,
        test_set,
        test_db,
        monkeypatch,
        test_organization,
        authenticated_user_id,
    ):
        _connected(monkeypatch)
        captured = {}

        def execute(db, test_set_id, endpoint_id, user, **kwargs):
            captured.update(kwargs, endpoint_id=endpoint_id)
            return {"test_run_id": uuid.uuid4(), "task_id": "task-1"}

        monkeypatch.setattr(start_module, "execute_test_set_on_endpoint", execute)
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["status"] == "queued" and "?run=" in body["url"]
        attributes = captured["test_configuration_attributes"]
        assert attributes["repeats"] == 2
        dev_run = attributes[DEV_RUN_KEY]
        assert dev_run["origin"] == RunOrigin.LOCAL.value
        assert dev_run["dev_session_id"] == session["session_id"]
        with scoped(test_db, test_organization.id, authenticated_user_id, session["project"]["id"]):
            stored = test_db.get(CodeVersion, uuid.UUID(dev_run["code_version_id"]))
            roles = {
                (item.entity_type, item.role)
                for item in test_db.query(models.DevSessionItem).filter_by(
                    dev_session_id=session["session_id"]
                )
            }
        assert stored.git_sha == CODE["git_sha"] and stored.dirty is True
        assert {("TestRun", "created"), ("Endpoint", "used"), ("TestSet", "used")} <= roles


class TestRunProbes:
    def test_estimate_lists_probes_and_says_why_it_runs_one_at_a_time(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS, EMAILS))
        response = _run(authenticated_client, session, test_set_id=test_set["id"], dry_run=True)

        estimate = response.json()
        assert estimate["probes"] == ["refunds", "emails"]
        assert estimate["execution"] == "sequential, because probe refunds is not partitioned"

    def test_partitioned_probes_keep_tests_parallel(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS, EMAILS))
        response = _run(
            authenticated_client,
            session,
            test_set_id=test_set["id"],
            dry_run=True,
            probes=["emails"],
        )

        estimate = response.json()
        assert estimate["probes"] == ["emails"]
        assert estimate["execution"].startswith("parallel")

    def test_an_unknown_probe_names_the_registered_ones(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS,))
        response = _run(
            authenticated_client, session, test_set_id=test_set["id"], dry_run=True, probes=["x"]
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "probe_not_found"
        assert "Registered: refunds" in detail["message"] and "@probe" in detail["fix"]

    def test_the_run_reads_its_probes_one_test_at_a_time(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS,))
        captured = {}

        def execute(db, test_set_id, endpoint_id, user, **kwargs):
            captured.update(kwargs)
            return {"test_run_id": uuid.uuid4(), "task_id": "task-1"}

        monkeypatch.setattr(start_module, "execute_test_set_on_endpoint", execute)
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_200_OK, response.text
        attributes = captured["test_configuration_attributes"]
        assert attributes["probes"] == ["refunds"]
        assert attributes["execution_mode"] == "Sequential"

    def test_no_probes_runs_parallel(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS,))
        captured = {}

        def execute(db, test_set_id, endpoint_id, user, **kwargs):
            captured.update(kwargs)
            return {"test_run_id": uuid.uuid4(), "task_id": "task-1"}

        monkeypatch.setattr(start_module, "execute_test_set_on_endpoint", execute)
        response = _run(authenticated_client, session, test_set_id=test_set["id"], probes=[])

        assert response.status_code == status.HTTP_200_OK, response.text
        attributes = captured["test_configuration_attributes"]
        assert "probes" not in attributes and "execution_mode" not in attributes

    def test_a_probe_no_process_serves_is_refused(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS,), served_probes=())
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_409_CONFLICT, response.text
        assert "probe refunds" in response.json()["detail"]["message"]


class TestCheckAgent:
    def _check(self, client, session, monkeypatch, connected, served, code=CODE):
        from rhesis.backend.app.routers import connector_enrollment as router_module

        async def statuses(project_id, envs):
            from rhesis.backend.app.services.connector.schemas import EnvironmentConnectionStatus

            return [EnvironmentConnectionStatus(environment="local", connected=connected)]

        async def served_names(project_id, env):
            return set(served), set()

        async def read_agent(project_id, env):
            return {"sdk_version": "0.24.0", "code": code, "probes": [REFUNDS]}

        manager = router_module.connection_manager
        monkeypatch.setattr(manager, "environment_statuses", statuses)
        monkeypatch.setattr(manager, "served_names", served_names)
        monkeypatch.setattr(router_module, "read_agent", read_agent)
        return client.get("/connector/check", headers={"X-Rhesis-Session": session["session_id"]})

    def test_not_connected_says_how_to_start_the_agent(
        self, authenticated_client, session, monkeypatch
    ):
        response = self._check(authenticated_client, session, monkeypatch, False, ())

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["state"] == "not_connected"
        assert body["code"] is None and body["probes"] == []
        assert [p["code"] for p in body["problems"]] == [CheckProblem.NO_CONNECTION.value]
        assert "RHESIS_ENVIRONMENT=local" in body["problems"][0]["fix"]

    def test_connected_reports_functions_and_code(
        self, authenticated_client, session, agent, monkeypatch
    ):
        response = self._check(authenticated_client, session, monkeypatch, True, ("handle",))

        body = response.json()
        assert body["state"] == "connected"
        # The route reads on its own session, which can't see the uncommitted endpoint.
        assert [(f["name"], f["connected"]) for f in body["functions"]] == [("handle", True)]
        assert body["code"] == {
            "sha": "4f2c1a9",
            "dirty": ["app/tools.py", "prompts/support.md"],
            "on_main": False,
        }
        assert {p["code"] for p in body["problems"]} == {CheckProblem.NO_TRACES.value}
        assert body["probes"] == [{"name": "refunds", "partitioned": False}]

    def test_an_old_sdk_is_named(self, authenticated_client, session, monkeypatch):
        response = self._check(
            authenticated_client, session, monkeypatch, True, ("handle",), code=None
        )

        codes = {p["code"] for p in response.json()["problems"]}
        assert CheckProblem.SDK_TOO_OLD.value in codes

    def test_functions_list_what_is_served_and_what_was_asked(self, agent):
        rows = check_module._functions({"handle": agent}, {"handle"}, "missing")
        assert rows == [
            {"name": "handle", "endpoint_id": str(agent.id), "connected": True},
            {"name": "missing", "endpoint_id": None, "connected": False},
        ]
        assert check_module._state(True, rows).value == "partly_connected"

    def test_otlp_spans_without_a_bridge_point_at_the_bridge(self):
        problems = check_module._connection_problems(
            models.Project(name="ts-agent"),
            "local",
            False,
            [],
            {"arriving": True, "last_seen_s": 5, "source": "otlp"},
        )
        assert [p["code"] for p in problems] == [CheckProblem.TRACES_WITHOUT_FUNCTION.value]
        assert "rhesis_bridge.py" in problems[0]["fix"]


class TestCodeVersion:
    def test_fingerprint_ignores_file_order_and_needs_a_sha(self):
        reordered = {**CODE, "dirty_files": list(reversed(CODE["dirty_files"]))}
        assert fingerprint(CODE) == fingerprint(reordered)
        assert fingerprint({**CODE, "error": "not a git repository"}) is None
        changed = {**CODE, "dirty_files": CODE["dirty_files"][:1]}
        assert fingerprint(changed) != fingerprint(CODE)

    def test_upsert_stores_once_per_project(
        self, test_db, session, test_organization, authenticated_user_id
    ):
        project_id = session["project"]["id"]
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            first = upsert_code_version(test_db, CODE, str(test_organization.id), project_id)
            again = upsert_code_version(
                test_db, {**CODE, "on_main": True}, str(test_organization.id), project_id
            )
        assert first.id == again.id
        assert again.on_main is True
        assert [f["path"] for f in first.dirty_files] == ["app/tools.py", "prompts/support.md"]

    def test_credentials_in_a_remote_are_dropped(
        self, test_db, session, test_organization, authenticated_user_id
    ):
        project_id = session["project"]["id"]
        code = {**CODE, "git_sha": "1" * 40, "remote_key": "https://u:tok@GitHub.com/acme/x.git"}
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            row = upsert_code_version(test_db, code, str(test_organization.id), project_id)
        assert row.remote_key == "github.com/acme/x"


class TestRepeats:
    @pytest.mark.parametrize(
        "attributes,expected",
        [(None, 1), ({}, 1), ({"repeats": 3}, 3), ({"repeats": 99}, 10), ({"repeats": 0}, 1)],
    )
    def test_run_repeats_is_bounded(self, attributes, expected):
        assert run_repeats(attributes) == expected

    def test_stamp_carries_origin_session_and_version(
        self, test_db, session, test_organization, authenticated_user_id
    ):
        project_id = session["project"]["id"]
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            stored = upsert_code_version(test_db, CODE, str(test_organization.id), project_id)
            run = models.TestRun(attributes={}, origin=RunOrigin.PLATFORM.value)
            dev_run = {
                "origin": "local",
                "dev_session_id": session["session_id"],
                "code_version_id": str(stored.id),
                "estimate_usd": 0.3,
            }
            stamp_dev_run(test_db, run, {DEV_RUN_KEY: dev_run})
        assert run.origin == "local"
        assert str(run.dev_session_id) == session["session_id"]
        assert run.attributes["version_info"] == {"git_sha": "4f2c1a9", "dirty": 2}
        assert run.attributes["version_info_source"] == "sdk"
        assert run.attributes["estimate_usd"] == 0.3


class TestSummaryWarnings:
    def test_a_local_run_without_code_or_usage_warns(self):
        from rhesis.backend.app.services.dev_run.summary import _warnings

        run = models.TestRun(
            origin=RunOrigin.LOCAL.value,
            attributes={"run_warnings": [RunWarning.CODE_CHANGED_DURING_RUN.value]},
        )
        codes = [w["code"] for w in _warnings(run, [])]
        assert codes == [
            RunWarning.CODE_CHANGED_DURING_RUN.value,
            RunWarning.NO_CODE_VERSION.value,
            RunWarning.RHESIS_USAGE_MISSING.value,
        ]


def test_agent_state_is_read_back(monkeypatch):
    import asyncio

    from tests.backend.fixtures.fake_redis import fake_redis_manager

    with fake_redis_manager():
        asyncio.run(code_module.remember_agent("p1", "LOCAL", "0.24.0", CODE))
        state = asyncio.run(code_module.read_agent("p1", "local"))
    assert state["sdk_version"] == "0.24.0" and state["code"]["git_sha"] == CODE["git_sha"]
