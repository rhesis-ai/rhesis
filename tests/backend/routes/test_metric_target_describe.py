"""POST /metrics/targets/describe: a target read from words, held to what the traces carry.

The traces are stored through the ingest route and the generation model is a fake that answers
as a model might, including with keys and values the traces don't hold: the route must report
those, never keep them.
"""

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from fastapi import status
from fastapi.testclient import TestClient
from rhesis.telemetry.attributes import AIAttributes

from rhesis.backend.app.schemas.metric import TARGET_DESCRIPTION_MAX_LENGTH
from rhesis.sdk.metrics.target_description import DESCRIPTION_MAX_LENGTH

DESCRIBE = "/metrics/targets/describe"
TRACES = "/telemetry/traces"
ROOT_SPAN = "function.chat"
TOOL_SPAN = "ai.tool.invoke"
CHANNEL = "app.channel"
DESCRIPTION = "every refund or cancellation, except for internal test chats"


def _span(project_id, trace_id, name, started, attributes, parent=None) -> Dict[str, Any]:
    return {
        "trace_id": trace_id,
        "span_id": uuid.uuid4().hex[:16],
        "parent_span_id": parent,
        "project_id": project_id,
        "environment": "development",
        "span_name": name,
        "span_kind": "INTERNAL",
        "start_time": started.isoformat(),
        "end_time": (started + timedelta(milliseconds=100)).isoformat(),
        "status_code": "OK",
        "attributes": attributes,
        "events": [],
        "links": [],
        "resource": {},
    }


def _store(client: TestClient, project_id: str, started: datetime, tools: List[tuple]) -> None:
    trace_id = uuid.uuid4().hex
    root = _span(project_id, trace_id, ROOT_SPAN, started, {})
    spans = [root] + [
        _span(
            project_id,
            trace_id,
            TOOL_SPAN,
            started + timedelta(milliseconds=10 * (i + 1)),
            {
                AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_TOOL_INVOKE,
                AIAttributes.TOOL_NAME: name,
                CHANNEL: channel,
            },
            parent=root["span_id"],
        )
        for i, (name, channel) in enumerate(tools)
    ]
    response = client.post(TRACES, json={"spans": spans})
    assert response.status_code == status.HTTP_200_OK, response.text


@pytest.fixture
def traces(authenticated_client: TestClient, db_project):
    """Four traces: refunds and a cancellation, one of them an internal chat."""
    project_id = str(db_project.id)
    now = datetime.now(timezone.utc)
    plan = [
        [("issue_refund", "web")],
        [("cancel_order", "web")],
        [("issue_refund", "internal")],
        [("lookup_order", "web")],
    ]
    for i, tools in enumerate(plan):
        _store(authenticated_client, project_id, now - timedelta(minutes=i), tools)
    return project_id


def _condition(field, op, *values):
    return {"field": field, "op": op, "values": list(values)}


class FakeModel:
    def __init__(self, answer):
        self.answer = answer

    def generate(self, prompt, schema=None):
        return self.answer


def _answer(*phrases, not_mapped=()):
    return {"on": "tool_call", "phrases": list(phrases), "not_mapped": list(not_mapped)}


def _phrase(text, *conditions, within=""):
    return {"phrase": text, "conditions": list(conditions), "within": within}


def _describe(client, project_id, answer, **body):
    with patch(
        "rhesis.backend.app.routers.metric.resolve_model", return_value=FakeModel(answer)
    ) as resolve:
        response = client.post(
            DESCRIBE, json={"project_id": project_id, "description": DESCRIPTION, **body}
        )
    return response, resolve


@pytest.mark.integration
class TestDescribeTarget:
    def test_each_phrase_becomes_a_checked_condition(self, authenticated_client, traces):
        answer = _answer(
            _phrase(
                "refund or cancellation",
                _condition("name", "in", "issue_refund", "cancel_order", "refund_v2"),
            ),
            _phrase("except for internal test chats", _condition(CHANNEL, "!=", "internal")),
        )

        response, _ = _describe(authenticated_client, traces, answer)

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert body["target"] == {
            "on": "tool_call",
            "where": [
                {"field": "name", "op": "in", "value": ["issue_refund", "cancel_order"]},
                {"field": CHANNEL, "op": "!=", "value": "internal"},
            ],
        }
        refunds, channel = body["readings"]
        assert (refunds["matching_traces"], channel["matching_traces"]) == (3, 3)
        assert any("refund_v2" in note for note in refunds["notes"])
        assert body["traces"] == 4
        assert body["preview"]["matching_traces"] == 2
        assert "issue_refund" in body["target_summary"]

    def test_a_key_or_value_the_traces_lack_is_never_kept(self, authenticated_client, traces):
        answer = _answer(
            _phrase("each refund", _condition("name", "==", "issue_refund")),
            _phrase("for gold customers", _condition("app.tier", "==", "gold")),
            _phrase("from the mobile app", _condition(CHANNEL, "==", "mobile")),
        )

        body = _describe(authenticated_client, traces, answer)[0].json()

        assert body["target"] == {"on": "tool_call", "name": "issue_refund"}
        reasons = {p["phrase"]: p["reason"] for p in body["not_mapped"]}
        assert "app.tier" in reasons["for gold customers"]
        assert "mobile" in reasons["from the mobile app"]

    def test_the_model_is_the_callers_generation_model(self, authenticated_client, traces):
        """Resolved through user_model_utils, so the call is billed to the caller's org."""
        answer = _answer(_phrase("each refund", _condition("name", "==", "issue_refund")))

        _, resolve = _describe(authenticated_client, traces, answer)

        resolve.assert_called_once()
        assert resolve.call_args.args[2] == "generation"

    def test_without_traces_there_is_nothing_to_read(self, authenticated_client, db_project):
        response, resolve = _describe(authenticated_client, str(db_project.id), _answer())

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "no recent traces" in response.json()["detail"]

    def test_a_project_the_caller_cant_see_is_refused(self, authenticated_client):
        response, resolve = _describe(authenticated_client, str(uuid.uuid4()), _answer())

        assert response.status_code in (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND)
        resolve.assert_not_called()

    def test_a_model_that_cant_be_reached_is_a_masked_502(self, authenticated_client, traces):
        class Unreachable:
            def generate(self, prompt, schema=None):
                raise ConnectionError("nodename nor servname provided")

        with patch("rhesis.backend.app.routers.metric.resolve_model", return_value=Unreachable()):
            response = authenticated_client.post(
                DESCRIBE, json={"project_id": traces, "description": DESCRIPTION}
            )

        assert response.status_code == status.HTTP_502_BAD_GATEWAY
        assert "could not be reached" in response.json()["detail"]
        assert "nodename" not in response.text

    def test_a_blank_description_is_refused(self, authenticated_client, traces):
        response = authenticated_client.post(
            DESCRIBE, json={"project_id": traces, "description": "   "}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY


@pytest.mark.unit
def test_the_length_limit_is_the_sdks():
    assert TARGET_DESCRIPTION_MAX_LENGTH == DESCRIPTION_MAX_LENGTH
