"""Work grouped by checkout and branch: the project from the repo, one group per checkout and
branch, discard, and the hosted MCP fallback to the caller's current group."""

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import DevSessionStatus
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.scope import bypass_tenant_filter
from tests.backend.dev_session.conftest import (
    WORK,
    begin,
    group_of,
    make_project,
    scoped,
    under_session,
    unique,
    work_headers,
)
from tests.backend.fixtures.rls import as_project
from tests.backend.fixtures.test_setup import create_test_api_token, create_test_user

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("project_check_uses_test_db")]

REMOTE = "https://token:ghp_secret@github.com/acme/{name}.git"
CHECKOUT = "c0ffee12"


def _key(name: str) -> str:
    return f"github.com/acme/{name}"


@pytest.fixture
def begun(authenticated_client, org_scope, readiness):
    """A checkout's first call in a new repository."""
    name = unique("support-agent")
    response = begin(authenticated_client, name, REMOTE.format(name=name), CHECKOUT)
    assert response.status_code == status.HTTP_200_OK, response.text
    return {**response.json(), "name": name}


class TestProject:
    def test_makes_a_project_named_after_the_repo(
        self, authenticated_client, test_db, authenticated_user_id, begun
    ):
        project = begun["project"]
        assert project["created"] is True
        assert begun["branch"] == begun["title"] == "main"
        assert begun["environment"] == f"local-{CHECKOUT}"
        assert begun["instance"] == {"kind": "local", "model_ready": True, "problems": []}

        row = test_db.get(models.Project, project["id"])
        assert row.name == project["name"] == begun["name"]
        assert row.attributes["repo"]["key"] == _key(project["name"])
        assert "ghp_secret" not in str(row.attributes)
        with bypass_tenant_filter():
            member = (
                test_db.query(ProjectMembership)
                .filter_by(project_id=row.id, user_id=authenticated_user_id)
                .first()
            )
        assert member is not None

    def test_matches_the_project_by_key(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, org_scope
    ):
        name = unique("agent")
        project = make_project(
            test_db,
            test_organization.id,
            authenticated_user_id,
            "Some other name",
            repo={"name": name, "key": _key(name), "remote_url": None},
        )

        body = begin(authenticated_client, name, f"git@github.com:acme/{name}.git").json()

        assert body["project"] == {"id": str(project.id), "name": project.name, "created": False}

    def test_matches_by_name_and_learns_the_key(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, org_scope
    ):
        name = unique("Agent")
        project = make_project(test_db, test_organization.id, authenticated_user_id, name)

        body = begin(authenticated_client, name.lower(), REMOTE.format(name=name)).json()

        assert body["project"]["id"] == str(project.id)
        test_db.refresh(project)
        assert project.attributes["repo"]["key"] == _key(name)

    def test_two_projects_with_the_name_is_ambiguous(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, org_scope
    ):
        name = unique("agent")
        first = make_project(test_db, test_organization.id, authenticated_user_id, name)
        second = make_project(test_db, test_organization.id, authenticated_user_id, name.upper())

        response = begin(authenticated_client, name, REMOTE.format(name=name))

        assert response.status_code == status.HTTP_409_CONFLICT
        detail = response.json()["detail"]
        assert detail["code"] == "ambiguous_project"
        assert {c["id"] for c in detail["candidates"]} == {str(first.id), str(second.id)}

    def test_a_project_header_skips_matching(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, org_scope
    ):
        project = make_project(test_db, test_organization.id, authenticated_user_id, unique("p"))

        body = begin(
            authenticated_client, unique("repo"), headers={"X-Project-Id": str(project.id)}
        ).json()

        assert body["project"] == {"id": str(project.id), "name": project.name, "created": False}

    def test_a_matched_project_the_caller_cannot_open_is_reported(
        self, client, test_db, test_organization, authenticated_user_id
    ):
        member = create_test_user(test_db, test_organization.id, f"{unique('m')}@rhesis-test.com")
        token = create_test_api_token(test_db, member)
        name = unique("agent")
        project = make_project(
            test_db, test_organization.id, authenticated_user_id, name, member=False
        )

        with scoped(test_db, test_organization.id, member.id):
            response = begin(client, name, headers={"Authorization": f"Bearer {token.token}"})

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "project_not_accessible"
        assert detail["project_id"] == str(project.id)

    def test_a_call_without_context_is_told_how_to_give_it(self, authenticated_client, org_scope):
        response = authenticated_client.post(f"{WORK}current")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        detail = response.json()["detail"]
        assert detail["code"] == "no_work_context"
        assert "rhesis init --show" in detail["fix"]


class TestGrouping:
    def _group(self, test_db, test_organization, user_id, begun, checkout=CHECKOUT, branch="main"):
        return group_of(
            test_db, test_organization.id, user_id, begun["project"]["id"], checkout, branch
        )

    def test_the_same_checkout_and_branch_join_one_group(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        first = self._group(test_db, test_organization, authenticated_user_id, begun)
        again = begin(
            authenticated_client, begun["name"], REMOTE.format(name=begun["name"]), CHECKOUT
        )

        assert again.json()["project"]["created"] is False
        assert self._group(test_db, test_organization, authenticated_user_id, begun).id == first.id

    @pytest.mark.parametrize(
        "checkout, branch",
        [(CHECKOUT, "fix-prices"), ("feed5678", "main")],
        ids=["branch", "clone"],
    )
    def test_another_branch_or_checkout_opens_its_own_group(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        begun,
        checkout,
        branch,
    ):
        first = self._group(test_db, test_organization, authenticated_user_id, begun)

        other = begin(
            authenticated_client, begun["name"], REMOTE.format(name=begun["name"]), checkout, branch
        ).json()

        assert other["project"]["id"] == begun["project"]["id"]
        assert other["branch"] == other["title"] == branch
        assert other["environment"] == f"local-{checkout}"
        group = self._group(
            test_db, test_organization, authenticated_user_id, begun, checkout, branch
        )
        assert group.id != first.id

    def test_reads_do_not_open_a_group(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        headers = work_headers(begun["name"], checkout_id=CHECKOUT, branch="only-reads")

        response = authenticated_client.get("/test_sets/", headers=headers)

        assert response.status_code == status.HTTP_200_OK, response.text
        group = self._group(
            test_db, test_organization, authenticated_user_id, begun, branch="only-reads"
        )
        assert group is None

    def _requirement(self, test_db, ids, project_id, group):
        """A requirement made by a call in *group*, as get_tenant_db_session records it."""
        with scoped(test_db, *ids, project_id), under_session(test_db, group.id):
            requirement = models.Requirement(name=unique("r"))
            test_db.add(requirement)
            test_db.flush()
        return requirement

    def test_discard_deletes_only_this_groups_creations(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        project_id = begun["project"]["id"]
        ids = (test_organization.id, authenticated_user_id)
        begin(authenticated_client, begun["name"], checkout_id=CHECKOUT, branch="other")
        here = self._group(test_db, test_organization, authenticated_user_id, begun)
        there = self._group(
            test_db, test_organization, authenticated_user_id, begun, branch="other"
        )
        with scoped(test_db, *ids, project_id):
            used = models.TestSet(name="Existing set")
            test_db.add(used)
            test_db.flush()
        made_here = self._requirement(test_db, ids, project_id, here)
        made_there = self._requirement(test_db, ids, project_id, there)

        response = authenticated_client.post(
            f"{WORK}discard", headers=work_headers(begun["name"], checkout_id=CHECKOUT)
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json() == {"branch": "main", "deleted": {"Requirement": 1}}
        with as_project(test_db, project_id):
            test_db.expire_all()
            assert test_db.get(models.Requirement, made_here.id).deleted_at is not None
            assert test_db.get(models.Requirement, made_there.id).deleted_at is None
            assert test_db.get(models.TestSet, used.id).deleted_at is None

    def test_after_a_discard_the_branch_starts_afresh(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        first = self._group(test_db, test_organization, authenticated_user_id, begun)
        first_id = first.id
        here = work_headers(begun["name"], checkout_id=CHECKOUT)

        authenticated_client.post(f"{WORK}discard", headers=here)
        begin(authenticated_client, begun["name"], checkout_id=CHECKOUT)

        test_db.expire_all()
        fresh = self._group(test_db, test_organization, authenticated_user_id, begun)
        assert fresh is not None and fresh.id != first_id
        with as_project(test_db, begun["project"]["id"]):
            old = test_db.get(models.DevSession, first_id)
            assert old.status == DevSessionStatus.DISCARDED.value


class TestCurrentGroup:
    def test_a_call_naming_the_group_acts_on_it(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        """The hosted MCP server names the caller's current group on context-free calls."""
        project_id = begun["project"]["id"]
        group = group_of(test_db, test_organization.id, authenticated_user_id, project_id, CHECKOUT)
        with scoped(test_db, test_organization.id, authenticated_user_id, project_id):
            with under_session(test_db, group.id):
                test_db.add(models.Requirement(name=unique("r")))
                test_db.flush()

        discarded = authenticated_client.post(
            f"{WORK}discard", headers={"X-Rhesis-Session": str(group.id)}
        )

        assert discarded.status_code == status.HTTP_200_OK, discarded.text
        assert discarded.json()["deleted"] == {"Requirement": 1}

    def test_another_member_cannot_name_your_group(
        self, client, test_db, test_organization, authenticated_user_id, begun
    ):
        member = create_test_user(test_db, test_organization.id, f"{unique('m')}@rhesis-test.com")
        test_db.add(
            ProjectMembership(
                project_id=begun["project"]["id"],
                user_id=member.id,
                organization_id=test_organization.id,
            )
        )
        test_db.flush()
        group = group_of(
            test_db, test_organization.id, authenticated_user_id, begun["project"]["id"], CHECKOUT
        )
        token = create_test_api_token(test_db, member).token

        with scoped(test_db, test_organization.id, member.id):
            response = client.post(
                f"{WORK}discard",
                headers={"Authorization": f"Bearer {token}", "X-Rhesis-Session": str(group.id)},
            )

        assert response.status_code == status.HTTP_403_FORBIDDEN
