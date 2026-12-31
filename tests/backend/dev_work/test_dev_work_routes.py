"""Work grouped by checkout and branch: the project from the repo, one group per checkout and
branch, and discard."""

import uuid

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import DevWorkStatus
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.scope import bypass_tenant_filter
from tests.backend.dev_work.conftest import (
    WORK,
    begin,
    group_of,
    make_project,
    project_of,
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
def begun(authenticated_client, org_scope, readiness, test_db):
    """A checkout's first write in a new repository."""
    name = unique("support-agent")
    response = begin(authenticated_client, name, REMOTE.format(name=name), CHECKOUT)
    assert response.status_code == status.HTTP_200_OK, response.text
    return {"project": {"id": project_of(test_db, name, CHECKOUT)}, "name": name}


class TestProject:
    def test_makes_a_project_named_after_the_repo(
        self, test_db, test_organization, authenticated_user_id, begun
    ):
        row = test_db.get(models.Project, begun["project"]["id"])
        assert row.name == begun["name"]
        assert row.attributes["repo"]["key"] == _key(begun["name"])
        assert "ghp_secret" not in str(row.attributes)
        with bypass_tenant_filter():
            member = (
                test_db.query(ProjectMembership)
                .filter_by(project_id=row.id, user_id=authenticated_user_id)
                .first()
            )
        assert member is not None
        group = group_of(test_db, test_organization.id, authenticated_user_id, row.id, CHECKOUT)
        assert group.branch == "main"
        assert group.repo["checkout_id"] == CHECKOUT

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

        begin(authenticated_client, name, f"git@github.com:acme/{name}.git")

        assert project_of(test_db, name) == str(project.id)

    def test_matches_by_name_and_learns_the_key(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, org_scope
    ):
        name = unique("Agent")
        project = make_project(test_db, test_organization.id, authenticated_user_id, name)

        begin(authenticated_client, name.lower(), REMOTE.format(name=name))

        assert project_of(test_db, name) == str(project.id)
        test_db.refresh(project)
        assert project.attributes["repo"]["key"] == _key(name)

    def test_a_read_neither_makes_nor_links_a_project(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, org_scope
    ):
        name = unique("Agent")
        project = make_project(test_db, test_organization.id, authenticated_user_id, name)
        unknown = unique("nothing-yet")

        for repo_name in (name, unknown):
            headers = work_headers(repo_name, REMOTE.format(name=repo_name), CHECKOUT)
            response = authenticated_client.get("/test_sets/", headers=headers)
            assert response.status_code == status.HTTP_200_OK, response.text

        test_db.refresh(project)
        assert "repo" not in (project.attributes or {})
        with bypass_tenant_filter():
            names = {p.name for p in test_db.query(models.Project).all()}
        assert unknown not in names

    def test_linking_by_name_needs_project_update(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        org_scope,
        monkeypatch,
    ):
        from rhesis.backend.app.services.dev_work import context

        name = unique("Agent")
        project = make_project(test_db, test_organization.id, authenticated_user_id, name)
        monkeypatch.setattr(
            context, "authorize", lambda principal, permission, **_: permission != "project:update"
        )

        response = begin(authenticated_client, name.lower(), REMOTE.format(name=name))

        # The write still lands in the project; only the link waits for someone who may edit it.
        assert response.status_code == status.HTTP_200_OK, response.text
        assert project_of(test_db, name) == str(project.id)
        test_db.refresh(project)
        assert "repo" not in (project.attributes or {})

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

        repo = unique("repo")
        begin(authenticated_client, repo, headers={"X-Project-Id": str(project.id)})

        assert project_of(test_db, repo) == str(project.id)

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
        response = authenticated_client.post(f"{WORK}discard")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        detail = response.json()["detail"]
        assert detail["code"] == "no_work_context"
        assert "git repository" in detail["fix"]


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

        assert again.status_code == status.HTTP_200_OK, again.text
        assert self._group(test_db, test_organization, authenticated_user_id, begun).id == first.id

    def test_two_first_writes_at_once_share_one_group(
        self, test_db, test_organization, authenticated_user_id, begun, monkeypatch
    ):
        from rhesis.backend.app.crud import dev_work as dev_work_crud
        from rhesis.backend.app.services.dev_work import service

        project_id = begun["project"]["id"]
        ids = (test_organization.id, authenticated_user_id)
        existing = self._group(test_db, test_organization, authenticated_user_id, begun)
        find = dev_work_crud.find_active_group
        seen = []

        def racing_find(*args):
            # The racing call looked before the other's insert; its own retry finds it.
            seen.append(args)
            return None if len(seen) == 1 else find(*args)

        monkeypatch.setattr(dev_work_crud, "find_active_group", racing_find)
        with scoped(test_db, *ids, project_id):
            project = test_db.get(models.Project, project_id)
            joined = service.open_or_join(
                test_db,
                user_id=str(authenticated_user_id),
                project=project,
                repo=dict(existing.repo),
                branch=existing.branch,
            )

        assert joined.id == existing.id and len(seen) == 2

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

        begin(
            authenticated_client, begun["name"], REMOTE.format(name=begun["name"]), checkout, branch
        )

        assert project_of(test_db, begun["name"], checkout, branch) == begun["project"]["id"]
        group = self._group(
            test_db, test_organization, authenticated_user_id, begun, checkout, branch
        )
        assert group.id != first.id
        assert group.branch == branch
        assert group.repo["checkout_id"] == checkout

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
        # The first write's test set, and the requirement made here.
        assert response.json() == {
            "branch": "main",
            "deleted": {"TestSet": 1, "Requirement": 1},
            "kept": {},
        }
        with as_project(test_db, project_id):
            test_db.expire_all()
            assert test_db.get(models.Requirement, made_here.id).deleted_at is not None
            assert test_db.get(models.Requirement, made_there.id).deleted_at is None
            assert test_db.get(models.TestSet, used.id).deleted_at is None

    def _made(self, test_db, ids, project_id, group, *rows):
        """Rows made by a call in *group*, as get_tenant_db_session records them."""
        with scoped(test_db, *ids, project_id), under_session(test_db, group.id):
            test_db.add_all(rows)
            test_db.flush()
        return rows

    def test_a_metric_or_tag_used_outside_the_work_is_kept(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        from rhesis.backend.app.models.test_set import test_set_metric_association

        project_id = begun["project"]["id"]
        ids = (test_organization.id, authenticated_user_id)
        here = self._group(test_db, test_organization, authenticated_user_id, begun)
        shared_metric, own_metric = (
            models.Metric(name=unique("m"), evaluation_prompt="p", score_type="binary")
            for _ in range(2)
        )
        shared_tag = models.Tag(name=unique("t"))
        self._made(test_db, ids, project_id, here, shared_metric, own_metric, shared_tag)
        with scoped(test_db, *ids, project_id):
            outside = models.TestSet(name="Someone else's set")
            test_db.add(outside)
            test_db.flush()
            test_db.execute(
                test_set_metric_association.insert().values(
                    test_set_id=outside.id,
                    metric_id=shared_metric.id,
                    organization_id=ids[0],
                    user_id=ids[1],
                )
            )
            test_db.add(
                models.TaggedItem(tag_id=shared_tag.id, entity_id=outside.id, entity_type="TestSet")
            )
            test_db.flush()

        response = authenticated_client.post(
            f"{WORK}discard", headers=work_headers(begun["name"], checkout_id=CHECKOUT)
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["kept"] == {"Metric": 1, "Tag": 1}
        assert response.json()["deleted"]["Metric"] == 1
        with as_project(test_db, project_id):
            test_db.expire_all()
            assert test_db.get(models.Metric, shared_metric.id).deleted_at is None
            assert test_db.get(models.Tag, shared_tag.id).deleted_at is None
            assert test_db.get(models.Metric, own_metric.id).deleted_at is not None

    @pytest.fixture
    def file_work(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        """Sync a file from a branch of this checkout, and discard a branch's work."""
        ids = (test_organization.id, authenticated_user_id)
        project_id = begun["project"]["id"]
        metric = {
            "name": unique("polite"),
            "evaluation_prompt": "Is it polite?",
            "score_type": "numeric",
            "min_score": 0,
            "max_score": 1,
            "threshold": 1,
        }
        requirement = unique("knows plans")

        def headers(branch):
            return work_headers(begun["name"], checkout_id=CHECKOUT, branch=branch)

        def sync(branch, *answers, key="plans", of_requirement=False):
            """The metric judges all tests, or only those of the requirement."""
            judges = {"metrics": [metric]}
            tests = [
                {
                    "key": f"t{n}",
                    "prompt": {"content": "Q", "expected_response": answer},
                    "requirement": requirement,
                }
                for n, answer in enumerate(answers)
            ]
            body = {
                "key": key,
                "name": "Plans",
                "test_set_type": "Single-Turn",
                "tests": tests,
                "source": {"branch": branch, "on_default_branch": branch == "main"},
                **(
                    {"requirements": [{"name": requirement, **judges}]}
                    if of_requirement
                    else judges
                ),
            }
            with scoped(test_db, *ids, project_id):
                response = authenticated_client.post(
                    "/test_sets/sync", json=body, headers=headers(branch)
                )
            assert response.status_code == status.HTTP_200_OK, response.text
            return response.json()

        def discard(branch):
            response = authenticated_client.post(f"{WORK}discard", headers=headers(branch))
            assert response.status_code == status.HTTP_200_OK, response.text
            return response.json()

        def live(result):
            """Of a sync's set, tests, metric and requirement, the ones not deleted."""
            with scoped(test_db, *ids, project_id):
                test_db.expire_all()
                rows = {"set": test_db.get(models.TestSet, uuid.UUID(result["id"]))}
                for test in result["tests"]:
                    row = test_db.get(models.Test, uuid.UUID(test["id"]))
                    rows[test["key"]] = row
                    rows["requirement"] = test_db.get(models.Requirement, row.requirement_id)
                lists = [result, *result["requirements"]]
                [metric_id] = [row["id"] for given in lists for row in given["metrics"]]
                rows["metric"] = test_db.get(models.Metric, uuid.UUID(metric_id))
                return {name for name, row in rows.items() if row.deleted_at is None}

        return sync, discard, live

    def test_a_preview_says_what_goes_and_changes_nothing(
        self, authenticated_client, begun, file_work
    ):
        sync, discard, live = file_work
        made = sync("feature", "21 days")
        headers = work_headers(begun["name"], checkout_id=CHECKOUT, branch="feature")
        preview = authenticated_client.post(f"{WORK}discard/preview", headers=headers)
        assert preview.status_code == status.HTTP_200_OK, preview.text
        assert live(made) == {"set", "t0", "requirement", "metric"}
        discarded = discard("feature")
        assert discarded["deleted"]["TestSet"] == 1
        assert preview.json() == discarded

    def test_a_file_the_default_branch_took_over_is_kept(self, file_work):
        """The branch made everything; its merged versions are the default branch's now."""
        sync, discard, live = file_work
        sync("feature", "21 days", "draft")
        merged = sync("main", "21 days", "yes")
        draft = sync("feature", "21 days", "another draft")
        answer = discard("feature")
        assert answer["kept"] == {"TestSet": 1, "Test": 1, "Requirement": 1, "Metric": 1}
        assert answer["deleted"]["Test"] == 2
        assert live(merged) == {"set", "t0", "t1", "requirement", "metric"}
        assert live(draft) == {"set", "t0", "requirement", "metric"}

    @pytest.mark.parametrize("other", ["main", "other"])
    def test_a_metric_another_file_gives_a_requirement_is_kept(self, file_work, other):
        """This branch made the version; a branch's file has no link to it, only its id."""
        sync, discard, live = file_work
        ours = sync("feature", "21 days", of_requirement=True)
        theirs = sync(other, "21 days", key="fees", of_requirement=True)
        assert discard("feature")["kept"] == {"Requirement": 1, "Metric": 1}
        assert live(theirs) == {"set", "t0", "requirement", "metric"}
        assert live(ours) == {"requirement", "metric"}

    def test_a_file_only_this_branch_synced_goes(self, file_work):
        sync, discard, live = file_work
        result = sync("feature", "21 days")
        assert "Test" not in discard("feature")["kept"]
        assert live(result) == set()

    def test_the_default_branchs_file_is_kept_on_its_own_branch(self, file_work):
        sync, discard, live = file_work
        result = sync("main", "21 days")
        discard("main")
        assert live(result) == {"set", "t0", "requirement", "metric"}

    def test_syncing_after_a_discard_brings_it_all_back(self, file_work):
        sync, discard, live = file_work
        first = sync("feature", "21 days")
        discard("feature")
        again = sync("feature", "21 days")
        assert again["tests"][0]["id"] == first["tests"][0]["id"]
        assert live(again) == {"set", "t0", "requirement", "metric"}

    def test_another_branch_brings_a_discarded_file_back_as_its_own(self, file_work):
        sync, discard, _ = file_work
        sync("feature", "21 days")
        discard("feature")
        again = sync("other", "30 days")
        assert again["shown"] and again["shown_branch"] == "other"

    @pytest.mark.parametrize("of_requirement", [False, True])
    @pytest.mark.parametrize(("run_status", "kept"), [("Queued", True), ("Completed", False)])
    def test_what_another_branchs_unfinished_run_plays_is_kept(
        self,
        file_work,
        test_db,
        test_organization,
        authenticated_user_id,
        begun,
        run_status,
        kept,
        of_requirement,
    ):
        """This branch saved the version first; the other one plays the same."""
        sync, discard, live = file_work
        ours = sync("feature", "21 days", "ours alone", of_requirement=of_requirement)
        theirs = sync("other", "21 days", of_requirement=of_requirement)
        assert theirs["tests"][0]["id"] == ours["tests"][0]["id"]
        versions = {kind: [row["id"] for row in theirs[kind]] for kind in ("tests", "metrics")}
        versions["requirements"] = {
            row["id"]: [metric["id"] for metric in row["metrics"]] for row in theirs["requirements"]
        }
        with scoped(test_db, test_organization.id, authenticated_user_id, begun["project"]["id"]):
            endpoint = models.Endpoint(name="Agent", connection_type="REST", url="http://a.test")
            state = models.Status(name=run_status)
            test_db.add_all([endpoint, state])
            test_db.flush()
            config = models.TestConfiguration(
                endpoint_id=endpoint.id,
                test_set_id=uuid.UUID(theirs["id"]),
                attributes={"versions": versions},
            )
            test_db.add(config)
            test_db.flush()
            test_db.add(models.TestRun(test_configuration_id=config.id, status_id=state.id))
            test_db.flush()

        discard("feature")

        assert live(theirs) == ({"set", "t0", "requirement", "metric"} if kept else set())

    def test_a_requirement_another_test_uses_is_kept(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        project_id = begun["project"]["id"]
        ids = (test_organization.id, authenticated_user_id)
        here = self._group(test_db, test_organization, authenticated_user_id, begun)
        [made] = self._made(test_db, ids, project_id, here, models.Requirement(name=unique("r")))
        with scoped(test_db, *ids, project_id):
            test_db.add(models.Test(requirement_id=made.id))
            test_db.flush()
        response = authenticated_client.post(
            f"{WORK}discard", headers=work_headers(begun["name"], checkout_id=CHECKOUT)
        )
        assert response.json()["kept"] == {"Requirement": 1}

    def test_a_target_a_kept_metric_follows_is_kept(
        self, authenticated_client, test_db, test_organization, authenticated_user_id, begun
    ):
        project_id = begun["project"]["id"]
        ids = (test_organization.id, authenticated_user_id)
        here = self._group(test_db, test_organization, authenticated_user_id, begun)
        target = models.SavedTarget(name=unique("t"), target={"on": "turn"})
        self._made(test_db, ids, project_id, here, target)
        with scoped(test_db, *ids, project_id):
            test_db.add(
                models.Metric(
                    name=unique("m"),
                    evaluation_prompt="p",
                    score_type="binary",
                    saved_target_id=target.id,
                )
            )
            test_db.flush()
        response = authenticated_client.post(
            f"{WORK}discard", headers=work_headers(begun["name"], checkout_id=CHECKOUT)
        )
        assert response.json()["kept"] == {"SavedTarget": 1}

    def test_a_type_the_caller_cannot_delete_refuses_the_whole_discard(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        begun,
        monkeypatch,
    ):
        from rhesis.backend.app.routers import dev_work as dev_work_router

        project_id = begun["project"]["id"]
        ids = (test_organization.id, authenticated_user_id)
        here = self._group(test_db, test_organization, authenticated_user_id, begun)
        [made] = self._made(test_db, ids, project_id, here, models.Requirement(name=unique("r")))
        monkeypatch.setattr(
            dev_work_router,
            "authorize",
            lambda principal, permission, **_: permission != "requirement:delete",
        )

        response = authenticated_client.post(
            f"{WORK}discard", headers=work_headers(begun["name"], checkout_id=CHECKOUT)
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN, response.text
        assert "requirement:delete" in response.json()["detail"]
        with as_project(test_db, project_id):
            test_db.expire_all()
            assert test_db.get(models.Requirement, made.id).deleted_at is None
            # The first write's test set stays too: nothing is deleted.
            assert self._group(test_db, test_organization, authenticated_user_id, begun)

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
            old = test_db.get(models.DevWork, first_id)
            assert old.status == DevWorkStatus.DISCARDED.value
