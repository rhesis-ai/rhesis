"""`rhesis check`, `rhesis run` and the run summary (contract sections 6, 7 and 9.4)."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import CheckProblem, RunOrigin, RunWarning
from rhesis.backend.app.models.code_version import CodeVersion
from rhesis.backend.app.services.dev_run import check as check_module
from rhesis.backend.app.services.dev_run import code_version as code_module
from rhesis.backend.app.services.dev_run import start as start_module
from rhesis.backend.app.services.dev_run.code_version import fingerprint, upsert_code_version
from rhesis.backend.app.services.dev_run.origin import DEV_RUN_KEY, stamp_dev_run
from rhesis.backend.app.services.test_set import run_repeats
from tests.backend.dev_session.conftest import (
    WORK,
    scoped,
    sdk_endpoint,
    unique,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("project_check_uses_test_db")]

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


@pytest.fixture
def agent(test_db, session, authenticated_user_id, test_organization):
    return sdk_endpoint(test_db, session, test_organization.id, authenticated_user_id)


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
    return client.post(f"{WORK}runs", json=payload, headers=session["headers"])


def _starts(monkeypatch, captured=None):
    """The run starts without a worker; what it was started with lands in ``captured``."""

    def execute(db, test_set_id, endpoint_id, user, **kwargs):
        if captured is not None:
            captured.update(kwargs, test_set_id=test_set_id, endpoint_id=endpoint_id)
        return {"test_run_id": uuid.uuid4(), "task_id": "task-1"}

    monkeypatch.setattr(start_module, "execute_test_set_on_endpoint", execute)


class TestBranchTestSet:
    """With no test set named, a set the branch made after its last run wins over that run's."""

    @pytest.fixture
    def make(self, test_db, session, agent, test_organization, authenticated_user_id):
        project_id = session["project"]["id"]
        group_id = uuid.UUID(session["session_id"])
        # Later than the items the fixtures recorded.
        start = datetime.now(timezone.utc) + timedelta(hours=1)
        common = {"organization_id": test_organization.id, "project_id": project_id}

        def record(entity_type, entity_id, minutes):
            test_db.add(
                models.DevSessionItem(
                    dev_session_id=group_id,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    role="created",
                    created_at=start + timedelta(minutes=minutes),
                    **common,
                )
            )

        def test_set(minutes):
            found = models.TestSet(name=unique("set"), user_id=authenticated_user_id, **common)
            test_db.add(found)
            test_db.flush()
            record("TestSet", found.id, minutes)
            return found

        def run(of, minutes):
            configuration = models.TestConfiguration(
                endpoint_id=agent.id, test_set_id=of.id, user_id=authenticated_user_id, **common
            )
            test_db.add(configuration)
            test_db.flush()
            found = models.TestRun(
                test_configuration_id=configuration.id, user_id=authenticated_user_id, **common
            )
            test_db.add(found)
            test_db.flush()
            record("TestRun", found.id, minutes)

        def chosen():
            test_db.flush()
            group = test_db.get(models.DevSession, group_id)
            return start_module.branch_test_set(test_db, group)

        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            yield test_set, run, chosen

    def test_a_set_created_after_the_last_run_wins(self, make):
        test_set, run, chosen = make
        old = test_set(0)
        run(old, 1)
        new = test_set(2)

        assert chosen().id == new.id

    def test_the_last_run_wins_over_sets_created_before_it(self, make):
        test_set, run, chosen = make
        ran = test_set(0)
        test_set(1)
        # A run named an older set on purpose; it stays the branch's set.
        run(ran, 2)

        assert chosen().id == ran.id

    def test_a_deleted_newer_set_falls_back_to_the_last_run(self, make, test_db):
        test_set, run, chosen = make
        ran = test_set(0)
        run(ran, 1)
        test_set(2).deleted_at = datetime.now(timezone.utc)

        assert chosen().id == ran.id


class TestRunAgent:
    def test_the_answer_states_cost_and_time(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch)
        _starts(monkeypatch)
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["test_set"] == {"id": test_set["id"], "name": test_set["name"]}
        estimate = response.json()["estimate"]
        assert (estimate["tests"], estimate["repeats"], estimate["conversations"]) == (2, 2, 4)
        assert estimate["basis"] == "no earlier run"
        assert estimate["cost_usd"]["agent"] is None
        assert estimate["minutes"]["low"] <= estimate["minutes"]["high"]
        assert "budget" not in estimate and "dry_run" not in estimate
        # Two tests can never show a change in a comparison, so it says so with the run.
        assert estimate["note"].startswith("With 2 tests, comparing this run")

    def test_the_basis_shows_the_last_runs_measured_cost_and_length(
        self,
        authenticated_client,
        session,
        agent,
        test_set,
        test_db,
        test_organization,
        authenticated_user_id,
        monkeypatch,
    ):
        from rhesis.backend.app.services.dev_run import estimate as estimate_module

        project_id = session["project"]["id"]
        common = {
            "organization_id": test_organization.id,
            "project_id": project_id,
            "user_id": authenticated_user_id,
        }
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            configuration = models.TestConfiguration(endpoint_id=agent.id, **common)
            done = models.Status(name="Completed", **common)
            test_db.add_all([configuration, done])
            test_db.flush()
            # 24 conversations of about 3.3 s each, 8 at a time: 11 s of wall time.
            run = models.TestRun(
                test_configuration_id=configuration.id,
                status_id=done.id,
                attributes={
                    "started_at": "2026-12-17T01:41:46+00:00",
                    "completed_at": "2026-12-17T01:41:57+00:00",
                    "total_tests": 24,
                },
                **common,
            )
            test_db.add(run)
            test_db.flush()
            test_db.add_all(
                models.TestResult(
                    test_run_id=run.id,
                    test_configuration_id=configuration.id,
                    test_metrics={"execution_time": 3335.4},
                    **common,
                )
                for _ in range(24)
            )
            test_db.flush()
        usage = {str(run.id): {"total_cost_usd": 0.0096, "models": ["gpt-4o-mini"]}}
        monkeypatch.setattr(estimate_module, "get_usage_statistics_for_runs", lambda *a, **k: usage)
        _connected(monkeypatch)
        _starts(monkeypatch)

        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        assert response.status_code == status.HTTP_200_OK, response.text
        estimate = response.json()["estimate"]
        assert estimate["basis"] == "last run of handle: 0.0004 USD and 3.3 s per conversation"
        # Minutes come from wall time: 11 s over 24 conversations, times 4 now.
        assert estimate["minutes"] == {"low": 0.1, "high": 0.2}

    def test_takes_this_branchs_test_set_and_only_function(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch)
        captured = {}
        _starts(monkeypatch, captured)
        response = authenticated_client.post(
            f"{WORK}runs", json={"repeats": 2}, headers=session["headers"]
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert str(captured["test_set_id"]) == test_set["id"]
        assert captured["endpoint_id"] == agent.id

    def test_several_functions_are_listed(
        self,
        authenticated_client,
        session,
        agent,
        test_set,
        test_db,
        test_organization,
        authenticated_user_id,
    ):
        other = sdk_endpoint(test_db, session, test_organization.id, authenticated_user_id)
        other.endpoint_metadata = {
            "sdk_connection": {**agent.endpoint_metadata["sdk_connection"], "function_name": "x"}
        }
        test_db.flush()
        response = authenticated_client.post(
            f"{WORK}runs", json={"test_set_id": test_set["id"]}, headers=session["headers"]
        )

        assert response.status_code == status.HTTP_409_CONFLICT, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "function_needed"
        assert detail["functions"] == ["handle", "x"]
        assert "--function" in detail["fix"]

    def test_a_branch_without_a_test_set_is_told_how_to_name_one(
        self, test_db, test_organization, authenticated_user_id, session
    ):
        from rhesis.backend.app.schemas.dev_run import RunAgentRequest
        from rhesis.backend.app.services.dev_session.errors import DevSessionProblem

        project_id = session["project"]["id"]
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            fresh = models.DevSession(
                organization_id=test_organization.id,
                project_id=project_id,
                user_id=authenticated_user_id,
                title="empty",
                branch="empty",
                repo={"name": "agent", "key": None, "remote_url": None, "checkout_id": None},
            )
            test_db.add(fresh)
            test_db.flush()
            with pytest.raises(DevSessionProblem) as refused:
                start_module._resolve_tests(test_db, fresh, RunAgentRequest())

        assert refused.value.code.value == "test_set_needed"
        assert "--test-set" in refused.value.fix

    def test_unknown_function_names_the_fix(self, authenticated_client, session, agent, test_set):
        response = _run(authenticated_client, session, test_set_id=test_set["id"], function="other")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        detail = response.json()["detail"]
        assert detail["code"] == "function_not_found"
        assert "Registered: handle" in detail["message"]
        assert "@endpoint" in detail["fix"]

    def _priced(self, monkeypatch, high):
        from rhesis.backend.app.services.dev_run import estimate as estimate_module

        monkeypatch.setattr(
            estimate_module,
            "rhesis_cost",
            lambda db, user, shape: estimate_module.Range(low=high / 2, high=high),
        )

    def test_an_expensive_run_is_not_held_back(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        self._priced(monkeypatch, 50)
        _connected(monkeypatch, served=())
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        # Nothing refuses a run on cost: the answer reports it.
        assert response.json()["detail"]["code"] == "not_connected"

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
        assert body["status"] == "queued"
        assert body["url"].endswith(f"/test-runs/{body['test_run_id']}")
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
        # The test set was made in this branch's work, so it stays a created item.
        assert {("TestRun", "created"), ("Endpoint", "used"), ("TestSet", "created")} <= roles

    def test_a_title_names_the_branchs_work(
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
        monkeypatch.setattr(
            start_module,
            "execute_test_set_on_endpoint",
            lambda *a, **k: {"test_run_id": uuid.uuid4(), "task_id": "task-1"},
        )
        title = "Refunds go out twice on a slow provider"

        response = _run(authenticated_client, session, test_set_id=test_set["id"], title=title)

        assert response.status_code == status.HTTP_200_OK, response.text
        with scoped(test_db, test_organization.id, authenticated_user_id, session["project"]["id"]):
            test_db.expire_all()
            group = test_db.get(models.DevSession, uuid.UUID(session["session_id"]))
        assert group.title == title and group.branch == "main"

    def test_a_run_without_work_context_says_how_to_give_it(
        self, authenticated_client, session, test_set
    ):
        payload = {"function": "handle", "test_set_id": test_set["id"]}

        response = authenticated_client.post(f"{WORK}runs", json=payload)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert response.json()["detail"]["code"] == "no_work_context"


class TestRunProbes:
    def test_estimate_lists_probes_and_says_why_it_runs_one_at_a_time(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS, EMAILS))
        _starts(monkeypatch)
        response = _run(authenticated_client, session, test_set_id=test_set["id"])

        estimate = response.json()["estimate"]
        assert estimate["probes"] == ["refunds", "emails"]
        assert estimate["execution"] == "sequential, because probe refunds is not partitioned"

    def test_partitioned_probes_keep_tests_parallel(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS, EMAILS))
        _starts(monkeypatch)
        response = _run(
            authenticated_client, session, test_set_id=test_set["id"], probes=["emails"]
        )

        estimate = response.json()["estimate"]
        assert estimate["probes"] == ["emails"]
        assert estimate["execution"].startswith("parallel")

    def test_an_unknown_probe_names_the_registered_ones(
        self, authenticated_client, session, agent, test_set, monkeypatch
    ):
        _connected(monkeypatch, probes=(REFUNDS,))
        response = _run(authenticated_client, session, test_set_id=test_set["id"], probes=["x"])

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
        return client.get("/connector/check", headers=session["headers"])

    def test_not_connected_says_how_to_start_the_agent(
        self, authenticated_client, session, monkeypatch
    ):
        response = self._check(authenticated_client, session, monkeypatch, False, ())

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["state"] == "not_connected"
        assert body["code"] is None and body["probes"] == []
        assert [p["code"] for p in body["problems"]] == [CheckProblem.NO_CONNECTION.value]
        assert "rhesis serve" in body["problems"][0]["fix"]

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
            }
            stamp_dev_run(test_db, run, {DEV_RUN_KEY: dev_run})
        assert run.origin == "local"
        assert str(run.dev_session_id) == session["session_id"]
        assert run.attributes["version_info"] == {"git_sha": "4f2c1a9", "dirty": 2}
        assert run.attributes["version_info_source"] == "sdk"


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


@pytest.mark.parametrize(
    ("value", "text"),
    [(0.00042, "0.00042"), (0.0004, "0.0004"), (3.3354, "3.3"), (21.4, "21"), (0.0, "0")],
)
def test_small_figures_keep_two_significant_digits(value, text):
    from rhesis.backend.app.services.dev_run.estimate import significant

    assert significant(value) == text
