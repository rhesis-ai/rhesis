"""The session page's data: one call with the plan, runs, failures, comparisons, changes
and items (contract 11). Built on the stored runs of the evidence tests."""

# ruff: noqa: F811 (the imported world fixture is requested by name)

from datetime import timedelta

import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.constants import SessionEventKind, SessionItemRole
from rhesis.backend.app.crud import dev_session as dev_session_crud
from tests.backend.routes.test_dev_run_evidence import BROKEN, METRIC, WHEN, world  # noqa: F401

REMOTE_KEY = "github.com/acme/support-agent"


@pytest.fixture
def session(world):
    db = world.db
    row = dev_session_crud.create_dev_session(
        db,
        organization_id=world.org,
        project_id=world.project.id,
        user_id=world.user,
        title="Fix double refunds",
        request="The refund flow sometimes refunds twice. Fix it, and prove it.",
        repo={"name": "support-agent", "key": REMOTE_KEY, "remote_url": None},
        budget_usd=2,
        plan={
            "summary": "Answers support chats and issues refunds.",
            "flows": [{"name": "Refunds", "risk": "high", "why": "Moves money"}],
            "test_set_ids": [str(world.test_set.id)],
            "probes": [{"name": "refunds", "reads": "refunds by test"}],
        },
    )
    db.commit()
    return row


def _runs(world, session):
    before = world.run(BROKEN, created=WHEN)
    after = world.run(set(), created=WHEN + timedelta(minutes=5))
    for run in (before, after):
        run.dev_session_id = session.id
    world.db.commit()
    return before, after


def _page(client, session):
    response = client.get(f"/dev_sessions/{session.id}/page")
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


class TestSessionPage:
    def test_an_empty_session_has_its_plan_and_nothing_else(self, authenticated_client, session):
        page = _page(authenticated_client, session)

        assert page["request"].endswith("prove it.")
        assert [t["name"] for t in page["plan"]["test_sets"]] == ["Refunds"]
        assert page["repo"]["web_url"] == f"https://{REMOTE_KEY}"
        assert (page["runs"], page["comparisons"], page["changes"]) == ([], [], [])
        assert page["spent_usd"] == 0 and page["budget_stop"] is None
        assert "dev_session:update" in page["permitted_actions"]

    def test_a_conversation_no_check_judged_says_why(self, authenticated_client, world, session):
        _, after = _runs(world, session)
        unjudged = (
            world.db.query(models.TestResult)
            .filter(models.TestResult.test_run_id == after.id)
            .order_by(models.TestResult.repeat_index, models.TestResult.test_id)
            .first()
        )
        unjudged.verdict = "inconclusive"
        unjudged.test_metrics = {
            "metrics": {METRIC: {"is_successful": None, "reason": "No changes named `refunds`."}}
        }
        world.db.commit()

        run = _page(authenticated_client, session)["runs"][1]

        assert run["failures"] == []
        not_judged = run["not_judged_samples"]
        assert not_judged["count"] == 1
        [sample] = not_judged["samples"]
        assert sample["reason"] == "No changes named `refunds`."
        assert sample["test"].startswith("Refund") and len(sample["trace_id"]) == 32

    def test_runs_come_in_order_with_their_failure_groups(
        self, authenticated_client, world, session
    ):
        before, after = _runs(world, session)

        page = _page(authenticated_client, session)

        first, second = page["runs"]
        assert (first["run"]["id"], second["run"]["id"]) == (str(before.id), str(after.id))
        assert first["test_set"]["name"] == "Refunds"
        [group] = first["failures"]
        assert group["metric"] == METRIC and group["tests"] == len(BROKEN)
        assert len(group["samples"]) == 3 and group["samples"][0]["test"].startswith("Refund")
        assert first["failure_groups"] == 1
        assert second["failures"] == [] and second["failure_groups"] == 0

    def test_a_comparison_keeps_what_compare_runs_returned(
        self, authenticated_client, world, session
    ):
        _, after = _runs(world, session)
        compared = authenticated_client.post(f"/test_runs/{after.id}/comparisons", json={})
        assert compared.status_code == status.HTTP_200_OK, compared.text

        [comparison] = _page(authenticated_client, session)["comparisons"]

        assert comparison["verdict"] == "better"
        assert comparison["result"]["metrics"][0]["name"] == METRIC
        assert comparison["result"]["url"].endswith(f"?comparison={comparison['id']}")

    def test_reads_changes_and_items_are_listed(self, authenticated_client, world, session):
        db = world.db
        for kind, data in (
            ("read", {"files": [{"path": "agent.py", "why": "entry point"}]}),
            ("read", {"files": [{"path": "agent.py"}], "summary": "Refund bot."}),
            (
                "change",
                {"files": ["agent.py"], "summary": "One refund per order", "sha": "abc1234"},
            ),
        ):
            dev_session_crud.add_event(db, session, kind, data)
        dev_session_crud.record_items(
            db.connection(),
            dev_session_id=session.id,
            organization_id=str(world.org),
            project_id=str(world.project.id),
            entities=[("TestSet", world.test_set.id), ("Test", world.tests[0].id)],
            role=SessionItemRole.CREATED,
        )
        db.commit()

        page = _page(authenticated_client, session)

        assert page["read"] == {
            "files": [{"path": "agent.py", "why": "entry point"}],
            "summary": "Refund bot.",
        }
        [change] = page["changes"]
        assert change["commit_url"] == f"https://{REMOTE_KEY}/commit/abc1234"
        by_type = {item["entity_type"]: item for item in page["items"]}
        assert by_type["TestSet"]["entries"] == [{"id": str(world.test_set.id), "name": "Refunds"}]
        assert by_type["Test"] == {
            "role": "created",
            "entity_type": "Test",
            "count": 1,
            "entries": [],
        }

    def test_a_budget_stop_shows_until_a_new_approval(self, authenticated_client, world, session):
        db = world.db
        stop = {"needed_usd": 0.6, "left_usd": 0.1}
        dev_session_crud.add_event(db, session, SessionEventKind.BUDGET_STOP.value, stop)
        db.commit()
        assert _page(authenticated_client, session)["budget_stop"]["needed_usd"] == 0.6

        dev_session_crud.add_event(
            db, session, SessionEventKind.APPROVAL.value, {"approved": "budget", "budget_usd": 5}
        )
        db.commit()
        assert _page(authenticated_client, session)["budget_stop"] is None
