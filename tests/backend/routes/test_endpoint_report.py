"""What an endpoint reports, through the endpoint routes."""

import uuid
from unittest.mock import patch

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from tests.backend.routes.endpoints import APIEndpoints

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
            "takes_history": False,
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
        assert targets["turn"]["availability"] == "not_seen"
        assert targets["tool_call"]["availability"] == "not_seen"
        # Every endpoint can run a whole test, if only of one message.
        assert targets["conversation"]["availability"] == "not_seen"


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
        assert (
            "Targets it can take: Each turn, The conversation, The whole run, Each tool call"
            in detail
        )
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

    def test_an_endpoint_lists_the_steps_it_cant_report(self, authenticated_client, db_project):
        """list_endpoints shows them to agents without a report read per endpoint."""
        endpoint = self._bare(authenticated_client, db_project)

        unreported = endpoint["unreported_targets"]

        assert "map context in the response mapping" in unreported["retrieval"].lower()
        assert "tool_call" not in unreported

    def test_create_refuses_a_reply_target_whose_criteria_read_what_cant_be_reported(
        self, authenticated_client, db_project
    ):
        """The skill and the Architect fell back to a turn judge of retrievals here."""
        endpoint = self._bare(authenticated_client, db_project)
        metric = {
            **_metric({"on": "turn"}),
            "evaluation_prompt": "The retrieved documents support the answer.",
        }

        response = authenticated_client.post(
            f"{METRICS.create}?endpoint_id={endpoint['id']}", json=metric
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        detail = response.json()["detail"]
        assert detail.startswith("The criteria read retrievals, and Support API can't report")
        assert "map context in the response mapping" in detail

    def test_an_update_leaving_criteria_and_target_alone_is_not_refused(
        self, authenticated_client, db_project
    ):
        endpoint = self._bare(authenticated_client, db_project)
        metric = authenticated_client.post(
            METRICS.create,
            json={
                **_metric({"on": "turn"}),
                "evaluation_prompt": "The retrieved documents support the answer.",
            },
        ).json()

        response = authenticated_client.put(
            f"{METRICS.put(metric['id'])}?endpoint_id={endpoint['id']}",
            json={"description": "Renamed."},
        )

        assert response.status_code == status.HTTP_200_OK, response.text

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


_GENERATED = {
    "name": "Refund Policy",
    "description": "Checks that each refund follows the policy.",
    "evaluation_prompt": "The refund amount is within the policy limit.",
    "evaluation_steps": "Step 1:\nRead the refund.\n---\nStep 2:\nScore it.",
    "reasoning": "Quote the amount.",
    "explanation": "A fail means a refund broke the policy.",
    "score_type": "numeric",
    "min_score": 0.0,
    "max_score": 1.0,
    "threshold": 0.5,
    "threshold_operator": ">=",
}


def _store_refund_trace(test_db, test_org_id, project_id, endpoint_id):
    from datetime import datetime, timedelta, timezone

    from rhesis.telemetry.attributes import AIAttributes
    from rhesis.telemetry.schemas import SpanKind, StatusCode

    from rhesis.backend.app.crud.telemetry import create_trace_spans
    from rhesis.backend.app.schemas.telemetry import OTELSpanCreate

    trace_id, root = uuid.uuid4().hex, uuid.uuid4().hex[:16]
    start = datetime.now(timezone.utc) - timedelta(hours=1)

    def span(span_id, parent, name, attributes):
        return OTELSpanCreate(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent,
            project_id=project_id,
            environment="development",
            span_name=name,
            span_kind=SpanKind.INTERNAL,
            start_time=start,
            end_time=start + timedelta(seconds=1),
            status_code=StatusCode.OK,
            attributes=attributes,
        )

    create_trace_spans(
        test_db,
        [
            span(
                root,
                None,
                "ai.endpoint.invoke",
                {AIAttributes.OPERATION_TYPE: "endpoint.invoke", "endpoint.id": endpoint_id},
            ),
            span(
                uuid.uuid4().hex[:16],
                root,
                "ai.tool.invoke",
                {
                    AIAttributes.OPERATION_TYPE: "tool.invoke",
                    AIAttributes.TOOL_NAME: "issue_refund",
                },
            ),
        ],
        organization_id=test_org_id,
    )


@pytest.mark.integration
class TestGenerateMetricForAnEndpoint:
    GENERATE = "rhesis.sdk.metrics.synthesizer.MetricSynthesizer.generate"

    def test_proposes_a_named_tool_call_the_endpoint_reports(
        self, authenticated_client, db_project, test_db, test_org_id
    ):
        endpoint = _create(authenticated_client, db_project, connection_type="SDK", url=None)
        _store_refund_trace(test_db, test_org_id, str(db_project.id), endpoint["id"])
        proposed = {"on": "tool_call", "name": "issue_refund"}

        with patch(self.GENERATE, return_value={**_GENERATED, "target": proposed}) as generate:
            response = authenticated_client.post(
                METRICS.generate,
                json={"prompt": "refunds follow policy", "endpoint_id": endpoint["id"]},
            )

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["config"]["target"] == proposed
        assert body["warnings"] == []
        report = generate.call_args.kwargs["report"]
        tools = next(kind for kind in report["kinds"] if kind["kind"] == "tool.invoke")
        assert tools["names"] == [{"name": "issue_refund", "count": 1}]
        tool_call = next(entry for entry in report["targets"] if entry["on"] == "tool_call")
        assert tool_call["availability"] == "seen"

    def test_answers_with_what_to_map_when_the_endpoint_rules_the_target_out(
        self, authenticated_client, db_project
    ):
        endpoint = _create(
            authenticated_client,
            db_project,
            name="Support API",
            endpoint_metadata={"propagate_trace_context": False},
        )
        generated = {**_GENERATED, "name": f"Retrieval Relevance {uuid.uuid4()}"}

        with patch(self.GENERATE, return_value={**generated, "target": {"on": "retrieval"}}):
            response = authenticated_client.post(
                METRICS.generate,
                json={"prompt": "documents are relevant", "endpoint_id": endpoint["id"]},
            )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        detail = response.json()["detail"]
        assert detail.startswith("No metric was created. Each retrieval can't be judged on")
        assert "map context in the response mapping" in detail
        saved = authenticated_client.get(
            METRICS.list, params={"$filter": f"name eq '{generated['name']}'"}
        )
        assert saved.json() == []

    def test_a_warning_names_the_target_by_its_value(self, authenticated_client):
        from rhesis.backend.app.services.metric_generation import build_generated_metric
        from rhesis.sdk.metrics.synthesizer import GeneratedMetric

        generated = GeneratedMetric.model_validate(
            {**_GENERATED, "target": {"on": "turn", "name": "issue_refund"}}
        ).model_dump()

        metric, warnings = build_generated_metric(generated)

        assert metric.config["target"] == {"on": "turn"}
        assert warnings[0].startswith("The proposed target (turn) doesn't fit")

    def test_a_target_the_metric_cant_take_falls_back(self, authenticated_client):
        proposed = {"on": "turn", "name": "issue_refund"}
        with patch(self.GENERATE, return_value={**_GENERATED, "target": proposed}):
            response = authenticated_client.post(METRICS.generate, json={"prompt": "anything"})

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["config"]["target"] == {"on": "turn"}
        assert "doesn't fit this metric" in response.json()["warnings"][0]

    def test_no_proposed_target_says_the_default_is_used(self, authenticated_client):
        generated = {**_GENERATED, "name": f"No Target {uuid.uuid4()}", "target": None}
        with patch(self.GENERATE, return_value=generated):
            response = authenticated_client.post(METRICS.generate, json={"prompt": "anything"})

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["config"]["target"] == {"on": "turn"}
        assert response.json()["warnings"][0].startswith("The generator proposed no target.")

    def test_unknown_endpoint(self, authenticated_client):
        with patch(self.GENERATE, return_value=dict(_GENERATED)):
            response = authenticated_client.post(
                METRICS.generate, json={"prompt": "anything", "endpoint_id": str(uuid.uuid4())}
            )
        assert response.status_code == status.HTTP_404_NOT_FOUND
