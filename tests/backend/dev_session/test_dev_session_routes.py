"""Dev session routes: start (project from the repo), read, update, keep, discard, log, list."""

import uuid

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import DevSessionStatus
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.scope import bypass_tenant_filter
from tests.backend.dev_session.conftest import (
    SESSIONS,
    make_project,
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
    response = start(authenticated_client, name, REMOTE.format(name=name))
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


class TestStart:
    def test_makes_a_project_named_after_the_repo(
        self, authenticated_client, test_db, authenticated_user_id, started
    ):
        project = started["project"]
        assert project["created"] is True
        assert started["instance"] == {"kind": "local", "model_ready": True, "problems": []}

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
    def test_the_plan_goes_on_the_timeline(self, authenticated_client, started):
        sid = started["session_id"]
        plan = {
            "summary": "Answers support chats. Issues refunds.",
            "flows": [{"name": "Refunds", "risk": "high", "why": "Moves money"}],
            "first_check": {"conversations": 5, "estimate_usd": 0.12},
        }

        response = authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": plan})

        assert response.status_code == status.HTTP_200_OK, response.text
        detail = authenticated_client.get(f"{SESSIONS}{sid}").json()
        assert detail["plan"]["flows"][0]["name"] == "Refunds"
        assert detail["events"][0].endswith(" plan: Answers support chats. Issues refunds")

    def test_a_plan_in_the_agents_own_words_is_kept(self, authenticated_client, started):
        """A plan is a note on the record: fields an agent adds are stored, not refused."""
        sid = started["session_id"]
        plan = {
            "summary": "Help bot quotes old prices.",
            "flow": "pricing questions",
            "checks": [{"name": "Factual accuracy"}],
            "flows": [{"name": "Pricing"}],
        }

        response = authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": plan})

        assert response.status_code == status.HTTP_200_OK, response.text
        detail = authenticated_client.get(f"{SESSIONS}{sid}").json()
        assert detail["plan"]["other"] == ["flow", "checks"]
        assert detail["plan"]["flows"][0]["name"] == "Pricing"

    def test_a_plan_still_needs_a_summary_and_real_ids(self, authenticated_client, started):
        sid = started["session_id"]
        for plan in ({"flow": "x"}, {"summary": "x", "test_set_ids": ["not-an-id"]}):
            response = authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": plan})
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, plan

    def test_a_plan_s_own_fields_are_capped(self, authenticated_client, started):
        sid = started["session_id"]
        plan = {"summary": "x", "notes": "y" * 30_000}
        response = authenticated_client.patch(f"{SESSIONS}{sid}", json={"plan": plan})
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "notes" in response.text

    def test_there_is_no_budget_or_approval(self, authenticated_client, started):
        sid = started["session_id"]
        for field in ({"budget_usd": 2}, {"approved": True}, {"approval_mode": "each_run"}):
            response = authenticated_client.patch(f"{SESSIONS}{sid}", json=field)
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, field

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
