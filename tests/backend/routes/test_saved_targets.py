"""Saved targets: CRUD, the metrics that follow one, edits reaching them, refused deletes,
project isolation, and "Evaluate spans like this"."""

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.genai import GEN_AI_TOOL_CALL_ARGS

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.project_membership import ProjectMembership
from rhesis.backend.app.scope import RequestScope
from rhesis.backend.metrics.metric_config import metric_model_to_config
from tests.backend.fixtures.rls import scope_to_project

SAVED = "/saved_targets/"
METRICS = "/metrics/"

REFUND = {"on": "tool_call", "name": "issue_refund", "within": "billing_agent"}
REFUND_OR_CANCEL = {
    "on": "tool_call",
    "within": "billing_agent",
    "where": [{"field": "name", "op": "in", "value": ["issue_refund", "cancel_order"]}],
}


@contextmanager
def _scope(test_db, organization_id, user_id, project_id):
    """Bind the ambient scope the next requests run in, as the request dependency does."""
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


@pytest.fixture
def in_project(test_db, test_organization, authenticated_user_id, db_project):
    with _scope(test_db, test_organization.id, authenticated_user_id, db_project.id):
        yield db_project


def _metric(name: str, **extra) -> dict:
    return {
        "name": name,
        "description": "Checks a refund.",
        "evaluation_prompt": "Is the refund within policy?",
        "score_type": "categorical",
        "categories": ["pass", "fail"],
        "passing_categories": ["pass"],
        **extra,
    }


def _save(client: TestClient, name="Refund tool calls in billing_agent", target=REFUND):
    response = client.post(SAVED, json={"name": name, "target": target})
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


@pytest.mark.integration
class TestSavedTargetCrud:
    def test_create_returns_the_target_in_words(self, authenticated_client, in_project):
        body = _save(authenticated_client)

        assert body["target"] == REFUND
        assert body["target_summary"] == (
            "each tool call named `issue_refund` inside `billing_agent`"
        )
        assert body["metric_count"] == 0
        assert body["project_id"] == str(in_project.id)

    def test_a_pass_rule_is_refused(self, authenticated_client, in_project):
        response = authenticated_client.post(
            SAVED,
            json={"name": "Most refunds", "target": {**REFUND, "aggregate": "any"}},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "set them on each metric" in response.text

    def test_an_invalid_target_names_the_problem(self, authenticated_client, in_project):
        response = authenticated_client.post(
            SAVED, json={"name": "Broken", "target": {"on": "conversation", "within": "x"}}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "within" in response.text

    def test_names_are_unique_in_a_project(self, authenticated_client, in_project):
        _save(authenticated_client)

        response = authenticated_client.post(
            SAVED, json={"name": "Refund tool calls in billing_agent", "target": {"on": "turn"}}
        )

        assert response.status_code in (status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT)
        assert "already exists" in response.text

    def test_list_counts_the_metrics_using_each(self, authenticated_client, in_project):
        saved = _save(authenticated_client)
        _save(authenticated_client, name="Order lookups", target={"on": "tool_call"})
        authenticated_client.post(
            METRICS, json=_metric("Refund follows policy", saved_target_id=saved["id"])
        )

        response = authenticated_client.get(SAVED)

        assert response.status_code == status.HTTP_200_OK
        counts = {row["name"]: row["metric_count"] for row in response.json()}
        assert counts == {"Order lookups": 0, "Refund tool calls in billing_agent": 1}


@pytest.mark.integration
class TestMetricsFollowingASavedTarget:
    def test_a_metric_names_it_and_keeps_its_own_pass_rule(self, authenticated_client, in_project):
        saved = _save(authenticated_client)

        response = authenticated_client.post(
            METRICS,
            json=_metric(
                "Refund follows policy",
                saved_target_name="Refund tool calls in billing_agent",
                config={"target": {"on": "turn", "aggregate": "share", "min_share": 0.9}},
            ),
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["saved_target"] == {"id": saved["id"], "name": saved["name"]}
        assert body["config"]["target"] == {**REFUND, "aggregate": "share", "min_share": 0.9}

    def test_a_question_the_saved_target_cant_answer_is_refused(
        self, authenticated_client, in_project
    ):
        """A test expects nothing of one step, whether the step comes from the metric or from
        the saved target it follows, on create, on update and when the target is edited."""
        step = _save(authenticated_client)
        question = {"evaluation_prompt": "Same as {{ expected.response }}?"}

        created = authenticated_client.post(
            METRICS, json=_metric("New", saved_target_id=step["id"], **question)
        )
        plain = authenticated_client.post(METRICS, json=_metric("Plain", **question)).json()
        updated = authenticated_client.put(
            f"{METRICS}{plain['id']}", json={"saved_target_id": step["id"]}
        )
        turn = _save(authenticated_client, name="Each turn", target={"on": "turn"})
        follows = authenticated_client.put(
            f"{METRICS}{plain['id']}", json={"saved_target_id": turn["id"]}
        )
        edited = authenticated_client.put(f"{SAVED}{turn['id']}", json={"target": REFUND})

        assert follows.status_code == status.HTTP_200_OK, follows.text
        for refused in (created, updated, edited):
            assert refused.status_code >= 400, refused.text
            assert "expects nothing of a single step" in refused.text

    def test_a_step_metric_can_move_to_a_turn_and_name_what_it_needs(
        self, authenticated_client, in_project
    ):
        turn = _save(authenticated_client, name="Each turn", target={"on": "turn"})
        metric = authenticated_client.post(
            METRICS, json=_metric("Moves", config={"target": {"on": "tool_call"}})
        ).json()

        response = authenticated_client.put(
            f"{METRICS}{metric['id']}",
            json={
                "saved_target_id": turn["id"],
                "evaluation_prompt": "Same as {{ expected.response }}?",
            },
        )

        assert response.status_code == status.HTTP_200_OK, response.text

    def test_an_unknown_name_is_refused(self, authenticated_client, in_project):
        response = authenticated_client.post(
            METRICS, json=_metric("Refund follows policy", saved_target_name="Nope")
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "No saved target “Nope”" in response.text

    def test_usages_list_the_metrics_with_their_pass_rule(self, authenticated_client, in_project):
        saved = _save(authenticated_client)
        authenticated_client.post(
            METRICS, json=_metric("Refund follows policy", saved_target_id=saved["id"])
        )

        response = authenticated_client.get(f"{SAVED}{saved['id']}/metrics")

        assert response.status_code == status.HTTP_200_OK
        assert [(m["name"], m["pass_rule_summary"]) for m in response.json()] == [
            ("Refund follows policy", "All tool calls must pass.")
        ]

    def test_an_edit_reaches_every_metric_and_names_them(
        self, authenticated_client, in_project, test_db, test_organization
    ):
        saved = _save(authenticated_client)
        first = authenticated_client.post(
            METRICS, json=_metric("Refund follows policy", saved_target_id=saved["id"])
        ).json()
        second = authenticated_client.post(
            METRICS,
            json=_metric(
                "Refund within order total",
                saved_target_id=saved["id"],
                config={"target": {"on": "tool_call", "aggregate": "any"}},
            ),
        ).json()

        response = authenticated_client.put(
            f"{SAVED}{saved['id']}", json={"target": REFUND_OR_CANCEL}
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert sorted(response.json()["metrics_updated"]) == [
            "Refund follows policy",
            "Refund within order total",
        ]
        targets = {
            m["name"]: m["config"]["target"]
            for m in (
                authenticated_client.get(f"{METRICS}{first['id']}").json(),
                authenticated_client.get(f"{METRICS}{second['id']}").json(),
            )
        }
        assert targets["Refund follows policy"] == REFUND_OR_CANCEL
        assert targets["Refund within order total"] == {**REFUND_OR_CANCEL, "aggregate": "any"}
        # The next run reads its metrics now, so it judges the edited target.
        loaded = get_metrics_by_ids(test_db, str(test_organization.id), [first["id"]])
        assert metric_model_to_config(loaded[0]).target == REFUND_OR_CANCEL

    def test_a_run_reads_the_saved_target_not_the_copy(
        self, authenticated_client, in_project, test_db, test_organization
    ):
        saved = _save(authenticated_client)
        metric = authenticated_client.post(
            METRICS,
            json=_metric(
                "Refund follows policy",
                saved_target_id=saved["id"],
                config={"target": {**REFUND, "aggregate": "any"}},
            ),
        ).json()
        # The definition changes under the metric's copy, as a racing edit would leave it.
        row = test_db.get(models.SavedTarget, saved["id"])
        row.target = REFUND_OR_CANCEL
        test_db.flush()

        loaded = get_metrics_by_ids(test_db, str(test_organization.id), [metric["id"]])

        assert metric_model_to_config(loaded[0]).target == {
            **REFUND_OR_CANCEL,
            "aggregate": "any",
        }

    def test_a_metric_every_project_shares_cant_follow_one(
        self, authenticated_client, in_project, test_db
    ):
        saved = _save(authenticated_client)
        shared = authenticated_client.post(METRICS, json=_metric("Shared refund judge")).json()
        test_db.query(models.Metric).filter(models.Metric.id == shared["id"]).update(
            {"project_id": None}
        )
        test_db.flush()

        response = authenticated_client.put(
            f"{METRICS}{shared['id']}", json={"saved_target_id": saved["id"]}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "its own project" in response.text

    def test_its_conditions_are_edited_on_the_saved_target_only(
        self, authenticated_client, in_project
    ):
        saved = _save(authenticated_client)
        metric = authenticated_client.post(
            METRICS, json=_metric("Refund follows policy", saved_target_id=saved["id"])
        ).json()

        refused = authenticated_client.put(
            f"{METRICS}{metric['id']}", json={"config": {"target": {"on": "turn"}}}
        )
        new_rule = authenticated_client.put(
            f"{METRICS}{metric['id']}",
            json={"config": {"target": {**REFUND, "aggregate": "any"}}},
        )

        assert refused.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "follows the saved target" in refused.text
        assert new_rule.status_code == status.HTTP_200_OK, new_rule.text
        assert new_rule.json()["config"]["target"]["aggregate"] == "any"

    def test_detach_keeps_a_copy_and_stops_following(self, authenticated_client, in_project):
        saved = _save(authenticated_client)
        metric = authenticated_client.post(
            METRICS, json=_metric("Refund follows policy", saved_target_id=saved["id"])
        ).json()

        detached = authenticated_client.put(
            f"{METRICS}{metric['id']}", json={"saved_target_id": None}
        )
        authenticated_client.put(f"{SAVED}{saved['id']}", json={"target": REFUND_OR_CANCEL})

        assert detached.status_code == status.HTTP_200_OK, detached.text
        assert detached.json()["saved_target"] is None
        after = authenticated_client.get(f"{METRICS}{metric['id']}").json()
        assert after["config"]["target"] == REFUND


@pytest.mark.integration
class TestDeletingASavedTarget:
    def test_one_in_use_is_refused_with_the_metrics_named(self, authenticated_client, in_project):
        saved = _save(authenticated_client)
        authenticated_client.post(
            METRICS, json=_metric("Refund follows policy", saved_target_id=saved["id"])
        )

        response = authenticated_client.delete(f"{SAVED}{saved['id']}")

        assert response.status_code == status.HTTP_409_CONFLICT
        assert "Refund follows policy" in response.text

    def test_one_no_metric_uses_is_deleted(self, authenticated_client, in_project):
        saved = _save(authenticated_client)

        response = authenticated_client.delete(f"{SAVED}{saved['id']}")

        assert response.status_code == status.HTTP_200_OK
        assert authenticated_client.get(f"{SAVED}{saved['id']}").status_code == 404
        # Its name is free again.
        _save(authenticated_client)


@pytest.mark.integration
class TestSavedTargetProjectIsolation:
    @pytest.fixture
    def other_project(self, test_db, test_organization, db_user, db_owner_user, db_status):
        project = Project(
            name=f"Other Saved Target Project {uuid.uuid4().hex[:6]}",
            user_id=db_user.id,
            owner_id=db_owner_user.id,
            organization_id=test_organization.id,
            status_id=db_status.id,
        )
        test_db.add(project)
        test_db.flush()
        return project

    def test_another_projects_target_is_invisible(
        self,
        authenticated_client,
        test_db,
        test_organization,
        authenticated_user_id,
        db_project,
        other_project,
    ):
        test_db.add(
            ProjectMembership(
                project_id=other_project.id,
                user_id=authenticated_user_id,
                organization_id=test_organization.id,
            )
        )
        test_db.flush()
        with _scope(test_db, test_organization.id, authenticated_user_id, db_project.id):
            saved = _save(authenticated_client)

        with _scope(test_db, test_organization.id, authenticated_user_id, other_project.id):
            listed = authenticated_client.get(SAVED).json()
            one = authenticated_client.get(f"{SAVED}{saved['id']}")
            linked = authenticated_client.post(
                METRICS, json=_metric("Elsewhere", saved_target_id=saved["id"])
            )

        assert listed == []
        assert one.status_code == status.HTTP_404_NOT_FOUND
        assert linked.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_rls_hides_the_row_from_another_project(
        self, test_db, test_organization, authenticated_user_id, db_project, other_project
    ):
        with _scope(test_db, test_organization.id, authenticated_user_id, db_project.id):
            row = models.SavedTarget(
                name="Scoped",
                target={"on": "turn"},
                organization_id=test_organization.id,
                project_id=db_project.id,
            )
            test_db.add(row)
            test_db.flush()
            row_id = row.id
        test_db.expunge_all()

        scope_to_project(test_db, other_project.id)
        from sqlalchemy import text

        seen = test_db.execute(
            text("SELECT count(*) FROM saved_target WHERE id = :id"), {"id": str(row_id)}
        ).scalar()
        scope_to_project(test_db, db_project.id)

        assert seen == 0


@pytest.mark.integration
class TestEvaluateSpansLikeThis:
    def test_proposes_kind_name_and_agent_never_the_call_id(
        self, authenticated_client, in_project, test_db
    ):
        project_id = str(in_project.id)
        trace_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc)

        def span(name, attributes, parent=None, offset=0):
            return {
                "trace_id": trace_id,
                "span_id": uuid.uuid4().hex[:16],
                "parent_span_id": parent,
                "project_id": project_id,
                "environment": "development",
                "span_name": name,
                "span_kind": "INTERNAL",
                "start_time": (now + timedelta(milliseconds=offset)).isoformat(),
                "end_time": (now + timedelta(milliseconds=offset + 50)).isoformat(),
                "status_code": "OK",
                "attributes": attributes,
                "events": [],
                "links": [],
                "resource": {},
            }

        agent = span(
            "ai.agent.invoke",
            {
                AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_AGENT_INVOKE,
                AIAttributes.AGENT_NAME: "billing_agent",
            },
        )
        tool = span(
            "ai.tool.invoke",
            {
                AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_TOOL_INVOKE,
                AIAttributes.TOOL_NAME: "issue_refund",
                AIAttributes.TOOL_CALL_ID: "call_8f3a21c09b4e",
                AIAttributes.FUNCTION_ARGS: '["ORD-123456", 40]',
                GEN_AI_TOOL_CALL_ARGS: '{"order_id": "ORD-123456", "amount": 40}',
            },
            parent=agent["span_id"],
            offset=5,
        )
        stored = authenticated_client.post("/telemetry/traces", json={"spans": [agent, tool]})
        assert stored.status_code == status.HTTP_200_OK, stored.text
        detail = authenticated_client.get(
            f"/telemetry/traces/{trace_id}", params={"project_id": project_id}
        ).json()
        db_id = detail["root_spans"][0]["children"][0]["id"]

        response = authenticated_client.get(f"/telemetry/spans/{db_id}/target_proposal")

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        checked = {c["part"]: c["value"] for c in body["conditions"] if c["checked"]}
        assert checked == {
            "kind": "tool.invoke",
            "name": "issue_refund",
            "within": "billing_agent",
        }
        assert body["target"] == REFUND
        offered = {c["field"] for c in body["conditions"]}
        assert AIAttributes.TOOL_CALL_ID not in offered
        assert not offered & {AIAttributes.FUNCTION_ARGS, GEN_AI_TOOL_CALL_ARGS}
        assert {
            AIAttributes.TOOL_CALL_ID,
            AIAttributes.FUNCTION_ARGS,
            GEN_AI_TOOL_CALL_ARGS,
        } <= set(body["left_out"])


@pytest.mark.integration
class TestMetricsForATarget:
    """ "Add to a metric" lists the metrics that can judge the spans first, searched by name."""

    def _create(self, client: TestClient, name: str, **extra) -> dict:
        response = client.post(METRICS, json=_metric(name, **extra))
        assert response.status_code == status.HTTP_200_OK, response.text
        return response.json()

    def test_metrics_that_can_judge_it_come_first(self, authenticated_client, in_project):
        conversation = self._create(
            authenticated_client,
            "Alpha refund conversation",
            class_name="GoalAchievementJudge",
            backend_type="rhesis",
        )
        judge = self._create(authenticated_client, "Zeta refund policy")
        assert "tool_call" not in conversation["supported_targets"]
        assert "tool_call" in judge["supported_targets"]

        response = authenticated_client.get(
            f"{METRICS}for-target", params={"on": "tool_call", "search": "REFUND"}
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [m["name"] for m in response.json()] == [
            "Zeta refund policy",
            "Alpha refund conversation",
        ]

    def test_search_matches_the_name_literally(self, authenticated_client, in_project):
        self._create(authenticated_client, "Refund 100% policy")
        self._create(authenticated_client, "Refund 1000 policy")

        response = authenticated_client.get(
            f"{METRICS}for-target", params={"on": "tool_call", "search": "100%"}
        )

        assert [m["name"] for m in response.json()] == ["Refund 100% policy"]
