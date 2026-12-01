"""GET /metrics/targets/availability: which of a project's endpoints give a target spans."""

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

import pytest
from fastapi import status
from rhesis.telemetry.attributes import AIAttributes
from sqlalchemy import text

from rhesis.backend.app.constants import (
    ENDPOINT_ID_SPAN_ATTRIBUTE,
    REPORTED_SPAN_SOURCE,
    AISpanAttributes,
    TargetAvailability,
)
from rhesis.backend.app.services import target_availability as service
from rhesis.sdk.metrics.conditions import ConditionOp, SpecialField
from rhesis.sdk.metrics.targets import TargetKind
from tests.backend.routes.endpoints import APIEndpoints
from tests.backend.routes.test_metric_target_preview import (
    CHANNEL,
    ROOT_SPAN,
    TOOL_SPAN,
    TRACES,
    _span,
    _tool,
)

AVAILABILITY = "/metrics/targets/availability"


def _endpoint(client, project_id: str, name: str, **extra: Any) -> Dict[str, Any]:
    response = client.post(
        APIEndpoints.ENDPOINTS.create,
        json={
            "name": name,
            "connection_type": "REST",
            "url": "https://api.example.com/chat",
            "project_id": project_id,
            **extra,
        },
    )
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


def _trace(client, project_id: str, endpoint_id: str, tools: List[Dict[str, Any]]) -> str:
    """A call to the endpoint: its root names the endpoint, with ``tools`` under it."""
    trace_id = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    root = _span(project_id, trace_id, ROOT_SPAN, now, {ENDPOINT_ID_SPAN_ATTRIBUTE: endpoint_id})
    spans = [root] + [
        _span(project_id, trace_id, TOOL_SPAN, now, tool, parent=root["span_id"]) for tool in tools
    ]
    response = client.post(TRACES, json={"spans": spans})
    assert response.status_code == status.HTTP_200_OK, response.text
    return trace_id


@pytest.fixture
def endpoints(authenticated_client, db_project):
    """Traced, with three calls (two refunds, one over email); bare, which maps no tool calls
    and sends no trace context; quiet, which could but sent nothing."""
    client, project_id = authenticated_client, str(db_project.id)
    traced = _endpoint(client, project_id, "A traced")
    bare = _endpoint(
        client,
        project_id,
        "B bare",
        response_mapping={"output": "$.answer"},
        endpoint_metadata={"propagate_trace_context": False},
    )
    quiet = _endpoint(client, project_id, "C quiet")
    _trace(
        client, project_id, traced["id"], [_tool("issue_refund", "{}", "ok", **{CHANNEL: "web"})]
    )
    _trace(
        client, project_id, traced["id"], [_tool("issue_refund", "{}", "ok", **{CHANNEL: "email"})]
    )
    _trace(client, project_id, traced["id"], [])
    return project_id, traced, bare, quiet


def _availability(client, project_id: str, target: Any, **params: Any):
    value = target if isinstance(target, str) else json.dumps(target)
    return client.get(AVAILABILITY, params={"project_id": project_id, "target": value, **params})


def _by_name(body: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {entry["name"]: entry for entry in body["endpoints"]}


@pytest.mark.integration
class TestTargetAvailability:
    def test_each_endpoint_says_whether_it_gives_the_target(self, authenticated_client, endpoints):
        project_id, *_ = endpoints

        response = _availability(authenticated_client, project_id, "tool_call")

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert [entry["name"] for entry in body["endpoints"]] == ["A traced", "B bare", "C quiet"]
        assert (body["partial"], body["more_endpoints"]) == (False, False)
        found = _by_name(body)
        assert found["A traced"]["availability"] == TargetAvailability.SEEN
        assert (found["A traced"]["traces"], found["A traced"]["recent_traces"]) == (2, 3)
        assert found["A traced"]["hint"] is None
        assert found["B bare"]["availability"] == TargetAvailability.NOT_POSSIBLE
        assert found["B bare"]["hint"].startswith("Map tool_calls in the response mapping")
        assert found["C quiet"]["availability"] == TargetAvailability.NOT_SEEN
        assert found["C quiet"]["hint"]

    def test_a_span_target_is_matched_with_its_conditions(self, authenticated_client, endpoints):
        project_id, *_ = endpoints
        target = {
            "on": TargetKind.SPAN,
            "where": [
                {"field": SpecialField.KIND, "op": ConditionOp.EQ, "value": "tool.invoke"},
                {"field": CHANNEL, "op": ConditionOp.EQ, "value": "email"},
            ],
        }

        found = _by_name(_availability(authenticated_client, project_id, target).json())

        assert found["A traced"]["availability"] == TargetAvailability.SEEN
        assert found["A traced"]["traces"] == 1

    def test_a_name_nobody_called_is_not_seen(self, authenticated_client, endpoints):
        project_id, *_ = endpoints
        target = {"on": TargetKind.TOOL_CALL, "name": "cancel_order"}

        found = _by_name(_availability(authenticated_client, project_id, target).json())

        assert found["A traced"]["availability"] == TargetAvailability.NOT_SEEN
        assert found["A traced"]["recent_traces"] == 3

    def test_a_whole_trace_target_is_seen_wherever_there_are_traces(
        self, authenticated_client, endpoints
    ):
        project_id, *_ = endpoints

        found = _by_name(_availability(authenticated_client, project_id, "run").json())

        assert (found["A traced"]["availability"], found["A traced"]["traces"]) == ("seen", 3)
        assert found["B bare"]["availability"] == TargetAvailability.NOT_SEEN
        assert found["B bare"]["hint"] is None

    def test_a_model_call_counts_only_recorded_spans(self, authenticated_client, endpoints):
        project_id, traced, *_ = endpoints
        _trace(
            authenticated_client,
            project_id,
            traced["id"],
            [
                {
                    AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_LLM_INVOKE,
                    AISpanAttributes.SPAN_SOURCE: REPORTED_SPAN_SOURCE,
                }
            ],
        )

        found = _by_name(_availability(authenticated_client, project_id, "model_call").json())

        assert found["A traced"]["availability"] == TargetAvailability.NOT_SEEN

    def test_at_most_twenty_endpoints_are_listed(self, authenticated_client, db_project):
        project_id = str(db_project.id)
        for index in range(service.MAX_AVAILABILITY_ENDPOINTS + 1):
            _endpoint(authenticated_client, project_id, f"Endpoint {index:02d}")

        body = _availability(authenticated_client, project_id, "turn").json()

        assert len(body["endpoints"]) == service.MAX_AVAILABILITY_ENDPOINTS
        assert body["more_endpoints"] is True

    def test_out_of_time_it_answers_from_settings(
        self, authenticated_client, endpoints, monkeypatch
    ):
        project_id, *_ = endpoints

        def slow(db, *args):
            db.execute(text("SELECT pg_sleep(1)"))
            return []

        monkeypatch.setattr(service, "REPORT_TIME_LIMIT_MS", 50)
        monkeypatch.setattr(service, "endpoint_target_counts", slow)

        body = _availability(authenticated_client, project_id, "tool_call").json()

        assert body["partial"] is True
        found = _by_name(body)
        assert found["A traced"]["availability"] == TargetAvailability.NOT_SEEN
        assert found["A traced"]["hint"] is None
        # Its traces weren't read, which is not the same as having none.
        assert found["A traced"]["recent_traces"] is None
        assert found["B bare"]["availability"] == TargetAvailability.NOT_POSSIBLE


@pytest.mark.integration
class TestTargetAvailabilityRefusals:
    def test_a_null_target_says_so(self, authenticated_client, db_project):
        response = _availability(authenticated_client, str(db_project.id), "null")

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert response.json()["detail"].startswith("Invalid target: null")

    def test_a_bad_target_is_refused_naming_the_problem(self, authenticated_client, db_project):
        response = _availability(authenticated_client, str(db_project.id), {"on": "trajectory"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert response.json()["detail"].startswith("Invalid target: ")

    def test_without_the_metrics_sdk_it_is_501(self, authenticated_client, db_project, monkeypatch):
        from rhesis.backend.app.routers import metric as metric_routes

        def no_sdk(_value):
            raise ImportError("rhesis.sdk")

        monkeypatch.setattr(metric_routes, "read_target", no_sdk)

        response = _availability(authenticated_client, str(db_project.id), "run")

        assert response.status_code == status.HTTP_501_NOT_IMPLEMENTED

    def test_days_are_bounded(self, authenticated_client, db_project):
        response = _availability(authenticated_client, str(db_project.id), "run", days=31)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_another_project_s_endpoints_are_not_listed(
        self, authenticated_client, endpoints, db_draft_project
    ):
        body = _availability(authenticated_client, str(db_draft_project.id), "run").json()

        assert body["endpoints"] == []
