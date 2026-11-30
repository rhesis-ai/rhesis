"""What an endpoint reports, through the endpoint routes."""

import uuid

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from .endpoints import APIEndpoints

ENDPOINTS = APIEndpoints.ENDPOINTS
METRICS = APIEndpoints.METRICS


def _create(client: TestClient, db_project, **extra) -> dict:
    response = client.post(
        ENDPOINTS.create,
        json={
            "name": f"Report Endpoint {uuid.uuid4()}",
            "connection_type": "REST",
            "url": "https://api.example.com/chat",
            "project_id": str(db_project.id),
            **extra,
        },
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


@pytest.mark.integration
class TestCapabilitiesOnResponses:
    def test_detail_and_list_carry_capabilities(self, authenticated_client, db_project):
        created = _create(
            authenticated_client,
            db_project,
            response_mapping={"output": "$.answer", "tool_calls": "$.tools"},
            endpoint_metadata={"propagate_trace_context": False},
        )
        assert created["capabilities"] == {
            "tracing": True,
            "trace_context": False,
            "connection_type": "REST",
            "mapped": ["output", "tool_calls"],
            "multi_turn": False,
        }

        detail = authenticated_client.get(ENDPOINTS.get(created["id"])).json()
        assert detail["capabilities"]["mapped"] == ["output", "tool_calls"]

        listed = authenticated_client.get(ENDPOINTS.list, params={"limit": 100}).json()
        row = next(item for item in listed if item["id"] == created["id"])
        assert row["capabilities"]["trace_context"] is False
        assert "report" not in row or row["report"] is None


@pytest.mark.integration
class TestReportRoutes:
    def test_report_route(self, authenticated_client, db_project):
        created = _create(authenticated_client, db_project)

        response = authenticated_client.get(f"/endpoints/{created['id']}/report?days=3")

        assert response.status_code == status.HTTP_200_OK
        report = response.json()
        assert report["endpoint_id"] == created["id"]
        assert report["traces"] == 0
        assert report["tier"] == "none"
        assert report["partial"] is False

    def test_days_are_bounded(self, authenticated_client, db_project):
        created = _create(authenticated_client, db_project)
        response = authenticated_client.get(f"/endpoints/{created['id']}/report?days=31")
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_unknown_endpoint(self, authenticated_client):
        response = authenticated_client.get(f"/endpoints/{uuid.uuid4()}/report")
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_detail_embeds_the_report_on_request(self, authenticated_client, db_project):
        created = _create(authenticated_client, db_project)

        plain = authenticated_client.get(ENDPOINTS.get(created["id"])).json()
        assert plain.get("report") is None

        detail = authenticated_client.get(
            ENDPOINTS.get(created["id"]), params={"include_report": "true"}
        ).json()
        assert detail["report"]["tier"] == "none"
        assert detail["capabilities"]["connection_type"] == "REST"
        targets = {entry["on"]: entry for entry in detail["report"]["targets"]}
        assert targets["turn"]["availability"] == "seen"
        assert targets["tool_call"]["availability"] == "not_seen"
        assert targets["conversation"]["availability"] == "not_possible"


def _metric(target: dict) -> dict:
    return {
        "name": f"Refund Policy {uuid.uuid4()}",
        "evaluation_prompt": "Refunds follow the policy.",
        "score_type": "numeric",
        "min_score": 0,
        "max_score": 1,
        "threshold": 0.5,
        "config": {"target": target},
    }


@pytest.mark.integration
class TestMetricTargetsOnAnEndpoint:
    def _bare(self, client, db_project) -> dict:
        """A REST endpoint that maps only tool calls and passes no trace context."""
        return _create(
            client,
            db_project,
            name="Support API",
            response_mapping={"output": "$.answer", "tool_calls": "$.tools"},
            endpoint_metadata={"propagate_trace_context": False},
        )

    def test_create_refuses_a_target_the_endpoint_rules_out(self, authenticated_client, db_project):
        endpoint = self._bare(authenticated_client, db_project)

        response = authenticated_client.post(
            f"{METRICS.create}?endpoint_id={endpoint['id']}", json=_metric({"on": "retrieval"})
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        detail = response.json()["detail"]
        assert detail.startswith("Each retrieval can't be judged on Support API")
        assert "Targets it can take: Each turn, The whole run, Each tool call" in detail
        assert "map context in the response mapping" in detail

    def test_create_warns_on_a_target_not_seen(self, authenticated_client, db_project):
        endpoint = self._bare(authenticated_client, db_project)

        response = authenticated_client.post(
            f"{METRICS.create}?endpoint_id={endpoint['id']}",
            json=_metric({"on": "tool_call", "name": "issue_refund"}),
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        [warning] = response.json()["warnings"]
        assert warning.startswith("No tool calls named issue_refund were seen on Support API")

    def test_without_an_endpoint_nothing_is_checked(self, authenticated_client):
        response = authenticated_client.post(METRICS.create, json=_metric({"on": "retrieval"}))
        assert response.status_code == status.HTTP_200_OK
        assert response.json()["warnings"] == []

    def test_update_checks_the_stored_target(self, authenticated_client, db_project):
        endpoint = self._bare(authenticated_client, db_project)
        metric = authenticated_client.post(METRICS.create, json=_metric({"on": "guardrail"})).json()

        response = authenticated_client.put(
            f"{METRICS.put(metric['id'])}?endpoint_id={endpoint['id']}",
            json={"description": "Checks each guardrail."},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "Each guardrail check can't be judged" in response.json()["detail"]

    def test_unknown_endpoint(self, authenticated_client):
        response = authenticated_client.post(
            f"{METRICS.create}?endpoint_id={uuid.uuid4()}", json=_metric({"on": "turn"})
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
