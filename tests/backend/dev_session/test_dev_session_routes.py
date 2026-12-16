"""Dev session routes: start (project from the repo), read, update, keep, discard, log, list."""

import uuid

import pytest
from fastapi import HTTPException, status

from rhesis.backend.app import models
from rhesis.backend.app.constants import DEV_SESSION_INFO_KEY, DevSessionStatus
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.scope import bypass_tenant_filter
from tests.backend.dev_session.conftest import (
    SESSIONS,
    approve,
    browser_headers,
    make_project,
    propose_and_approve,
    scoped,
    start,
    under_session,
    unique,
)
from tests.backend.fixtures.rls import as_project
from tests.backend.fixtures.test_setup import create_test_api_token, create_test_user

pytestmark = pytest.mark.integration

REMOTE = "https://token:ghp_secret@github.com/acme/{name}.git"


def _key(name: str) -> str:
    return f"github.com/acme/{name}"


@pytest.fixture
def started(authenticated_client, org_scope, readiness):
    """A session in a new project, as start_session leaves it."""
    name = unique("support-agent")
    response = start(authenticated_client, name, REMOTE.format(name=name), budget_usd=2)
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


class TestStart:
    def test_makes_a_project_named_after_the_repo(
        self, authenticated_client, test_db, authenticated_user_id, started
    ):
        project = started["project"]
        assert project["created"] is True
        assert started["url"].endswith(f"/sessions/{started['session_id']}")
        assert started["instance"] == {"kind": "local", "model_ready": True, "problems": []}
        assert started["budget_usd"] == 2.0
        assert started["approval_mode"] == "plan"

        row = test_db.get(models.Project, project["id"])
        assert row.name == project["name"]
        assert row.attributes["repo"]["key"] == _key(project["name"])
        assert "ghp_secret" not in str(row.attributes)
        with bypass_tenant_filter():
            member = (
                test_db.query(ProjectMembership)
                .filter_by(project_id=row.id, user_id=authenticated_user_id)
                .first()
            )
        assert member is not None

    def test_a_long_request_gives_a_short_title(
        self,
        authenticated_client,
        org_scope,
        readiness,
        test_db,
        test_organization,
        authenticated_user_id,
    ):
        request = (
            "Customers say our help assistant gives wrong answers about plans, pricing, "
            "retention and API limits and the old pages. Find out why and fix it."
        )
        started = start(authenticated_client, unique("title"), request=request).json()
        project_id = started["project"]["id"]
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            session = test_db.get(models.DevSession, started["session_id"])
        assert len(session.title) <= 80
        assert session.title.startswith("Customers say our help assistant")
        assert session.title.endswith("…")
        assert session.request == request

    def test_matches_the_project_by_key(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        org_scope,
        readiness,
    ):
        name = unique("agent")
        project = make_project(
            test_db,
            test_organization.id,
            authenticated_user_id,
            "Some other name",
            repo={"name": name, "key": _key(name), "remote_url": None},
        )

        body = start(authenticated_client, name, f"git@github.com:acme/{name}.git").json()

        assert body["project"] == {"id": str(project.id), "name": project.name, "created": False}

    def test_matches_by_name_and_learns_the_key(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        org_scope,
        readiness,
    ):
        name = unique("Agent")
        project = make_project(test_db, test_organization.id, authenticated_user_id, name)

        body = start(authenticated_client, name.lower(), REMOTE.format(name=name)).json()

        assert body["project"]["id"] == str(project.id)
        test_db.refresh(project)
        assert project.attributes["repo"]["key"] == _key(name)

    def test_a_project_linked_to_another_repo_is_not_matched_by_name(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        org_scope,
        readiness,
    ):
        name = unique("agent")
        other = make_project(
            test_db,
            test_organization.id,
            authenticated_user_id,
            name,
            repo={"name": name, "key": "gitlab.com/else/agent", "remote_url": None},
        )

        body = start(authenticated_client, name, REMOTE.format(name=name)).json()

        assert body["project"]["created"] is True
        assert body["project"]["id"] != str(other.id)

    def test_two_projects_with_the_name_is_ambiguous(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        org_scope,
        readiness,
    ):
        name = unique("agent")
        first = make_project(test_db, test_organization.id, authenticated_user_id, name)
        second = make_project(test_db, test_organization.id, authenticated_user_id, name.upper())

        response = start(authenticated_client, name, REMOTE.format(name=name))

        assert response.status_code == status.HTTP_409_CONFLICT
        detail = response.json()["detail"]
        assert detail["code"] == "ambiguous_project"
        assert "project_id" in detail["fix"]
        assert {c["id"] for c in detail["candidates"]} == {str(first.id), str(second.id)}

    def test_project_id_skips_matching(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        org_scope,
        readiness,
    ):
        project = make_project(test_db, test_organization.id, authenticated_user_id, unique("p"))

        body = start(authenticated_client, unique("repo"), project_id=str(project.id)).json()

        assert body["project"] == {"id": str(project.id), "name": project.name, "created": False}

    def test_a_matched_project_the_caller_cannot_open_is_reported(
        self, client, test_db, test_organization, authenticated_user_id, readiness
    ):
        member = create_test_user(test_db, test_organization.id, f"{unique('m')}@rhesis-test.com")
        token = create_test_api_token(test_db, member)
        name = unique("agent")
        project = make_project(
            test_db, test_organization.id, authenticated_user_id, name, member=False
        )

        with scoped(test_db, test_organization.id, member.id):
            response = client.post(
                SESSIONS,
                json={"request": "Test refunds", "repo": {"name": name}},
                headers={"Authorization": f"Bearer {token.token}"},
            )

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "project_not_accessible"
        assert detail["project_id"] == str(project.id)


class TestRead:
    def test_reads_from_any_project_scope(self, authenticated_client, test_db, started, db_project):
        # The client is now scoped to an unrelated project (db_project sets the GUC).
        response = authenticated_client.get(f"{SESSIONS}{started['session_id']}")

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["status"] == "active"
        assert body["project"]["id"] == started["project"]["id"]
        assert body["repo"]["key"].startswith("github.com/acme/")
        assert body["events"] == [] and "runs" not in body
        assert "dev_session:update" in body["permitted_actions"]

    def test_an_unknown_session_is_404_with_a_fix(self, authenticated_client, org_scope):
        response = authenticated_client.get(f"{SESSIONS}{uuid.uuid4()}")

        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.json()["detail"]["code"] == "session_not_found"


class TestTimeline:
    def _log(self, client, session_id, kind, data):
        return client.post(f"{SESSIONS}{session_id}/events", json={"kind": kind, "data": data})

    def test_logged_entries_come_back_one_line_each(self, authenticated_client, started):
        sid = started["session_id"]
        read = self._log(
            authenticated_client,
            sid,
            "read",
            {"files": [{"path": "app/agent.py", "why": "entry point"}], "summary": "Refunds."},
        )
        change = self._log(
            authenticated_client,
            sid,
            "change",
            {"files": ["app/tools.py", "prompts/a.md"], "summary": "Retry once"},
        )
        assert read.status_code == change.status_code == status.HTTP_200_OK, read.text
        assert uuid.UUID(read.json()["event_id"])

        body = authenticated_client.get(f"{SESSIONS}{sid}").json()

        assert body["event_count"] == 2
        assert body["events"][0].endswith(" read: 1 file. Refunds")
        assert body["events"][1].endswith(" change: app/tools.py, prompts/a.md. Retry once")

    def test_backend_kinds_and_bad_data_are_refused(self, authenticated_client, started):
        sid = started["session_id"]
        run = self._log(authenticated_client, sid, "run", {"test_run_id": "x"})
        bad = self._log(authenticated_client, sid, "note", {"words": "hi"})

        assert run.status_code == bad.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert run.json()["detail"]["code"] == "invalid_event_kind"
        assert "log_session" in bad.json()["detail"]["fix"]


class TestUpdate:
    def test_plan_and_approved_budget_go_on_the_timeline(self, authenticated_client, started):
        sid = started["session_id"]
        plan = {
            "summary": "Answers support chats. Issues refunds.",
            "flows": [{"name": "Refunds", "risk": "high", "why": "Moves money"}],
            "first_check": {"conversations": 5, "estimate_usd": 0.12},
        }

        update = {"plan": plan, "budget_usd": 5, "approved": True}
        response = authenticated_client.patch(f"{SESSIONS}{sid}", json=update)

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["budget_usd"] == 5.0
        # An agent's approved=true is a proposal: it is told to send the link and wait.
        assert body["approval"]["state"] == "needed"
        assert body["approval"]["url"].endswith(f"/sessions/{sid}?approve=1")
        assert "wait" in body["approval"]["next_step"]
        detail = authenticated_client.get(f"{SESSIONS}{sid}").json()
        assert detail["plan"]["flows"][0]["name"] == "Refunds"
        assert detail["events"][0].endswith(" plan: Answers support chats. Issues refunds")
        assert detail["events"][1].endswith(
            " approval: plan and budget, 5.0 USD, proposed by the agent"
        )


class TestApproval:
    def test_only_a_person_in_the_browser_can_approve(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        sid = started["session_id"]
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 3, "approved": True})

        # An API key (what the CLI or MCP server would hold) is refused.
        refused = authenticated_client.post(
            f"{SESSIONS}{sid}/approval", json={"budget_usd": 3, "plan_fingerprint": "x"}
        )
        assert refused.status_code == status.HTTP_403_FORBIDDEN
        page = authenticated_client.get(f"{SESSIONS}{sid}/page").json()
        assert page["approval"]["state"] == "needed" and page["approval"]["can_approve"] is False

        browser = browser_headers(test_db, authenticated_user_id)
        before = authenticated_client.get(f"{SESSIONS}{sid}/page", headers=browser).json()
        assert before["approval"]["can_approve"] is True
        approved = approve(authenticated_client, test_db, authenticated_user_id, sid)
        assert approved.status_code == status.HTTP_200_OK, approved.text
        after = authenticated_client.get(f"{SESSIONS}{sid}/page", headers=browser).json()
        assert after["approval"]["state"] == "approved"
        assert after["approval"]["approved_budget_usd"] == 3.0
        assert after["approval"]["can_approve"] is False

    def test_an_app_token_from_browser_sign_in_cannot_approve(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        from rhesis.backend.app.auth.token_utils import create_session_token

        sid = started["session_id"]
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 3, "approved": True})
        user = test_db.get(models.User, authenticated_user_id)
        # What `rhesis login` holds: a session token for an app (azp), not the person's own.
        app_token = create_session_token(user, azp="https://cli.example/client.json", epoch=0)
        response = authenticated_client.post(
            f"{SESSIONS}{sid}/approval",
            json={"budget_usd": 3, "plan_fingerprint": "x"},
            headers={"Authorization": f"Bearer {app_token}"},
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_agents_cannot_log_an_approval_as_the_developer(self, authenticated_client, started):
        sid = started["session_id"]
        response = authenticated_client.post(
            f"{SESSIONS}{sid}/events",
            json={"kind": "approval", "data": {"budget_usd": 2, "by": "developer"}},
        )
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_raising_the_budget_needs_a_new_approval(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        sid = started["session_id"]
        propose_and_approve(authenticated_client, test_db, authenticated_user_id, sid)
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 9})
        page = authenticated_client.get(
            f"{SESSIONS}{sid}/page", headers=browser_headers(test_db, authenticated_user_id)
        ).json()
        assert page["approval"]["state"] == "needed" and page["approval"]["can_approve"]

    def test_an_approval_is_for_the_budget_the_page_showed(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        sid = started["session_id"]
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 1, "approved": True})
        browser = browser_headers(test_db, authenticated_user_id)
        shown = authenticated_client.get(f"{SESSIONS}{sid}/page", headers=browser).json()
        # The agent raises the budget while the developer has the page open.
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 500})

        response = authenticated_client.post(
            f"{SESSIONS}{sid}/approval",
            json={"budget_usd": 1, "plan_fingerprint": shown["approval"]["plan_fingerprint"]},
            headers=browser,
        )

        assert response.status_code == status.HTTP_409_CONFLICT
        assert response.json()["detail"]["code"] == "approval_stale"
        page = authenticated_client.get(f"{SESSIONS}{sid}/page", headers=browser).json()
        assert page["approval"]["state"] == "needed"

    def test_a_plan_changed_since_the_page_loaded_is_refused(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        sid = started["session_id"]
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 2, "approved": True})
        browser = browser_headers(test_db, authenticated_user_id)
        shown = authenticated_client.get(f"{SESSIONS}{sid}/page", headers=browser).json()
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": {"summary": "Deletes data"}})

        response = authenticated_client.post(
            f"{SESSIONS}{sid}/approval",
            json={"budget_usd": 2, "plan_fingerprint": shown["approval"]["plan_fingerprint"]},
            headers=browser,
        )

        assert response.json()["detail"]["code"] == "approval_stale"

    def test_changing_the_plan_after_approval_needs_a_new_one(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        sid = started["session_id"]
        propose_and_approve(authenticated_client, test_db, authenticated_user_id, sid)
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": {"summary": "Something else"}})
        page = authenticated_client.get(
            f"{SESSIONS}{sid}/page", headers=browser_headers(test_db, authenticated_user_id)
        ).json()
        assert page["approval"]["state"] == "needed"

    def test_adding_the_ids_it_created_keeps_the_approval(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        sid = started["session_id"]
        plan = {"summary": "Check the prices"}
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": plan})
        propose_and_approve(authenticated_client, test_db, authenticated_user_id, sid)
        ids = {"requirement_ids": [str(uuid.uuid4())], "test_set_ids": [str(uuid.uuid4())]}
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": {**plan, **ids}})
        page = authenticated_client.get(
            f"{SESSIONS}{sid}/page", headers=browser_headers(test_db, authenticated_user_id)
        ).json()
        assert page["approval"]["state"] == "approved"

    def test_once_mode_stays_approved_after_creating(
        self, authenticated_client, started, test_db, test_organization, authenticated_user_id
    ):
        sid, project_id = started["session_id"], started["project"]["id"]
        propose_and_approve(authenticated_client, test_db, authenticated_user_id, sid)
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            _create_under(test_db, sid, "After approval")
        page = authenticated_client.get(
            f"{SESSIONS}{sid}/page", headers=browser_headers(test_db, authenticated_user_id)
        ).json()
        assert page["approval"]["state"] == "approved"

    def test_nothing_to_approve_without_a_budget(
        self, authenticated_client, org_scope, readiness, test_db, authenticated_user_id
    ):
        sid = start(authenticated_client, unique("no-budget")).json()["session_id"]
        browser = browser_headers(test_db, authenticated_user_id)
        page = authenticated_client.get(f"{SESSIONS}{sid}/page", headers=browser).json()
        assert page["approval"]["state"] == "no_budget" and not page["approval"]["can_approve"]
        response = authenticated_client.post(
            f"{SESSIONS}{sid}/approval",
            json={"budget_usd": 0, "plan_fingerprint": page["approval"]["plan_fingerprint"]},
            headers=browser,
        )
        assert response.status_code == status.HTTP_409_CONFLICT

    def test_keep_ends_the_session(self, authenticated_client, started):
        sid = started["session_id"]

        kept = authenticated_client.patch(f"{SESSIONS}{sid}", json={"status": "kept"})
        note = authenticated_client.post(
            f"{SESSIONS}{sid}/events", json={"kind": "note", "data": {"text": "late"}}
        )
        reopen = authenticated_client.patch(f"{SESSIONS}{sid}", json={"status": "active"})

        assert kept.status_code == status.HTTP_200_OK, kept.text
        assert kept.json()["status"] == "kept" and kept.json()["ended_at"]
        assert note.status_code == status.HTTP_409_CONFLICT
        assert note.json()["detail"]["code"] == "session_ended"
        assert reopen.json()["detail"]["code"] == "invalid_status_change"
        assert authenticated_client.get(f"{SESSIONS}{sid}").json()["status"] == "kept"

    def test_discard_deletes_what_it_created_and_not_what_it_used(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, started
    ):
        sid, project_id = started["session_id"], started["project"]["id"]
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            used = models.TestSet(name="Existing set")
            test_db.add(used)
            test_db.flush()
            with under_session(test_db, sid):
                created = models.TestSet(name="Made in the session")
                test_db.add(created)
                test_db.flush()

        body = authenticated_client.get(f"{SESSIONS}{sid}").json()
        assert body["items"] == {"created": {"TestSet": 1}}

        response = authenticated_client.patch(f"{SESSIONS}{sid}", json={"status": "discarded"})

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["status"] == DevSessionStatus.DISCARDED.value
        with as_project(test_db, project_id):
            test_db.expire_all()
            assert test_db.get(models.TestSet, created.id).deleted_at is not None
            assert test_db.get(models.TestSet, used.id).deleted_at is None


def _create_under(test_db, sid, name):
    """A create made in the session, as an X-Rhesis-Session request makes it."""
    from rhesis.backend.app.services.dev_session.scope import bind_dev_session

    bind_dev_session(test_db, sid)
    try:
        with test_db.begin_nested():
            test_db.add(models.TestSet(name=name))
            test_db.flush()
    finally:
        bind_dev_session(test_db, None)
        test_db.info.pop(DEV_SESSION_INFO_KEY, None)


def _set_mode(client, test_db, user_id, sid, mode):
    return client.put(
        f"{SESSIONS}{sid}/approval_mode",
        json={"approval_mode": mode},
        headers=browser_headers(test_db, user_id),
    )


class TestApprovalMode:
    def test_agents_cannot_set_it(self, authenticated_client, org_scope, readiness, started):
        sid = started["session_id"]
        patched = authenticated_client.patch(f"{SESSIONS}{sid}", json={"approval_mode": "plan"})
        put = authenticated_client.put(
            f"{SESSIONS}{sid}/approval_mode", json={"approval_mode": "plan"}
        )
        new = start(authenticated_client, unique("mode"), approval_mode="plan")

        assert patched.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert put.status_code == status.HTTP_403_FORBIDDEN
        assert new.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_the_developer_sets_it_in_the_browser(
        self, authenticated_client, started, test_db, authenticated_user_id
    ):
        sid = started["session_id"]
        response = _set_mode(authenticated_client, test_db, authenticated_user_id, sid, "each_run")

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["approval_mode"] == "each_run"
        page = authenticated_client.get(
            f"{SESSIONS}{sid}/page", headers=browser_headers(test_db, authenticated_user_id)
        ).json()
        assert page["approval"]["can_change_mode"] is True

    def test_each_create_needs_an_approval_per_create(
        self, authenticated_client, started, test_db, test_organization, authenticated_user_id
    ):
        sid, project_id = started["session_id"], started["project"]["id"]
        mode = _set_mode(authenticated_client, test_db, authenticated_user_id, sid, "each_create")
        assert mode.status_code == status.HTTP_200_OK, mode.text

        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            with pytest.raises(HTTPException) as refused:
                _create_under(test_db, sid, "Before approval")
        assert refused.value.status_code == status.HTTP_409_CONFLICT
        assert refused.value.detail["code"] == "not_approved"
        assert refused.value.detail["approve_url"].endswith(f"/sessions/{sid}?approve=1")

        propose_and_approve(authenticated_client, test_db, authenticated_user_id, sid)
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            _create_under(test_db, sid, "Approved")

        # The approval went with that create.
        page = authenticated_client.get(
            f"{SESSIONS}{sid}/page", headers=browser_headers(test_db, authenticated_user_id)
        ).json()
        assert page["approval"]["state"] == "needed"
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            with pytest.raises(HTTPException):
                _create_under(test_db, sid, "Second one")

    def test_each_run_needs_an_approval_per_run(
        self,
        authenticated_client,
        started,
        test_db,
        test_organization,
        authenticated_user_id,
    ):
        from rhesis.backend.app.constants import EntityType, SessionItemRole
        from rhesis.backend.app.crud.dev_session import get_dev_session, record_items
        from rhesis.backend.app.services.dev_session.approval import is_approved

        sid, project_id = started["session_id"], started["project"]["id"]
        _set_mode(authenticated_client, test_db, authenticated_user_id, sid, "each_run")
        propose_and_approve(authenticated_client, test_db, authenticated_user_id, sid)

        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            session = get_dev_session(test_db, uuid.UUID(sid))
            assert is_approved(test_db, session)
            record_items(
                test_db.connection(),
                dev_session_id=session.id,
                organization_id=str(test_organization.id),
                project_id=project_id,
                entities=[(EntityType.TEST_RUN.value, uuid.uuid4())],
                role=SessionItemRole.CREATED,
            )
            assert not is_approved(test_db, session)


class TestOtherMembers:
    def test_another_member_can_read_but_not_change_it(
        self, client, test_db, test_organization, started
    ):
        member = create_test_user(test_db, test_organization.id, f"{unique('m')}@rhesis-test.com")
        test_db.add(
            ProjectMembership(
                project_id=started["project"]["id"],
                user_id=member.id,
                organization_id=test_organization.id,
            )
        )
        test_db.flush()
        headers = {"Authorization": f"Bearer {create_test_api_token(test_db, member).token}"}
        url = f"{SESSIONS}{started['session_id']}"

        with scoped(test_db, test_organization.id, member.id):
            read = client.get(url, headers=headers)
            keep = client.patch(url, json={"status": "kept"}, headers=headers)

        assert read.status_code == status.HTTP_200_OK, read.text
        assert "dev_session:update" not in read.json()["permitted_actions"]
        assert keep.status_code == status.HTTP_403_FORBIDDEN

    def test_another_member_in_the_browser_sees_no_approve_button(
        self, authenticated_client, client, test_db, test_organization, started
    ):
        sid = started["session_id"]
        authenticated_client.patch(f"{SESSIONS}{sid}", json={"budget_usd": 3, "approved": True})
        member = create_test_user(test_db, test_organization.id, f"{unique('m')}@rhesis-test.com")
        test_db.add(
            ProjectMembership(
                project_id=started["project"]["id"],
                user_id=member.id,
                organization_id=test_organization.id,
            )
        )
        test_db.flush()

        with scoped(test_db, test_organization.id, member.id):
            page = client.get(
                f"{SESSIONS}{sid}/page", headers=browser_headers(test_db, member.id)
            ).json()

        assert page["approval"]["state"] == "needed"
        assert page["approval"]["can_approve"] is False
        assert page["approval"]["can_change_mode"] is False


class TestList:
    def test_newest_first_and_filtered_by_status(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, started
    ):
        project_id = started["project"]["id"]
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            second = start(authenticated_client, unique("repo"), project_id=project_id).json()
            authenticated_client.patch(f"{SESSIONS}{second['session_id']}", json={"status": "kept"})

            listed = authenticated_client.get(SESSIONS)
            active = authenticated_client.get(SESSIONS, params={"status": "active"}).json()

        assert listed.headers["X-Total-Count"] == "2"
        assert [s["id"] for s in listed.json()] == [second["session_id"], started["session_id"]]
        assert [s["id"] for s in active] == [started["session_id"]]
