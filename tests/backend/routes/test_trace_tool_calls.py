"""A trace's tool calls as a test's expected tool calls, through the telemetry route."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import status
from rhesis.telemetry.attributes import AIAttributes, AIEvents
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.schemas import SpanEvent, SpanKind, StatusCode

from rhesis.backend.app.crud.project import create_project
from rhesis.backend.app.crud.telemetry import create_trace_spans
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.schemas.validators import validate_test_config_content
from rhesis.backend.app.services.telemetry.evaluation_trace import stored_evaluation_trace
from rhesis.backend.metrics.applicability import (
    expected_tool_calls,
    expected_tool_calls_per_turn,
)
from rhesis.sdk.metrics import Expectations, ToolCallTrajectory
from rhesis.sdk.telemetry.reported_spans import reported_spans
from tests.backend.fixtures.rls import as_project

CONVERSATION_INPUT = ConversationContext.SpanAttributes.CONVERSATION_INPUT
LOOKUP = {"name": "lookup_order", "arguments": {"order_id": "ORD-1"}}
REFUND = {"name": "issue_refund", "arguments": {"order_id": "ORD-1", "amount": 40}}


def _root(trace_id, project_id, offset_s=0, turn=None):
    start = datetime.now(timezone.utc) - timedelta(hours=1) + timedelta(seconds=offset_s)
    attributes = {AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_ENDPOINT_INVOKE}
    if turn is not None:
        attributes[CONVERSATION_INPUT] = f"message {turn}"
    return OTELSpanCreate(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        project_id=project_id,
        environment="development",
        span_name="ai.endpoint.invoke",
        span_kind=SpanKind.SERVER,
        start_time=start,
        end_time=start + timedelta(seconds=2),
        status_code=StatusCode.OK,
        attributes=attributes,
    )


def _recorded(parent, call, offset_ms):
    start = parent.start_time + timedelta(milliseconds=offset_ms)
    return OTELSpanCreate(
        trace_id=parent.trace_id,
        span_id=uuid.uuid4().hex[:16],
        parent_span_id=parent.span_id,
        project_id=parent.project_id,
        environment="development",
        span_name="ai.tool.invoke",
        span_kind=SpanKind.INTERNAL,
        start_time=start,
        end_time=start + timedelta(milliseconds=50),
        status_code=StatusCode.OK,
        attributes={
            AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_TOOL_INVOKE,
            AIAttributes.TOOL_NAME: call["name"],
        },
        events=[
            SpanEvent(
                name=AIEvents.TOOL_INPUT,
                timestamp=start,
                attributes={AIAttributes.TOOL_INPUT_CONTENT: json.dumps(call["arguments"])},
            )
        ],
    )


def _reported(parent, *calls):
    """The spans the invoker writes for tool calls a response mapping exposes."""
    return [
        OTELSpanCreate.model_validate(span.model_dump())
        for span in reported_spans({"tool_calls": list(calls)}, parent)
    ]


def _store(db, org_id, spans):
    create_trace_spans(db, spans, organization_id=org_id)


def _get(client, trace_id, project_id):
    return client.get(f"/telemetry/traces/{trace_id}/tool_calls", params={"project_id": project_id})


def _single_turn(db, org_id, project_id, recorded=(), reported=()):
    trace_id = uuid.uuid4().hex
    root = _root(trace_id, project_id)
    spans = [root] + [_recorded(root, call, 10 * (i + 1)) for i, call in enumerate(recorded)]
    spans += _reported(root, *reported) if reported else []
    _store(db, org_id, spans)
    return trace_id


def _conversation(db, org_id, project_id, *turns):
    trace_id = uuid.uuid4().hex
    spans = []
    for index, calls in enumerate(turns):
        root = _root(trace_id, project_id, offset_s=10 * index, turn=index + 1)
        spans += [root] + [_recorded(root, call, 10 * (i + 1)) for i, call in enumerate(calls)]
    _store(db, org_id, spans)
    return trace_id


@pytest.mark.integration
class TestTraceToolCallsRoute:
    def test_recorded_calls(self, authenticated_client, test_db, test_org_id, db_project):
        project = str(db_project.id)
        trace_id = _single_turn(test_db, test_org_id, project, recorded=[LOOKUP, REFUND])

        response = _get(authenticated_client, trace_id, project)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json() == {"tool_calls": [LOOKUP, REFUND], "per_turn": None, "turns": 1}

    def test_reported_calls(self, authenticated_client, test_db, test_org_id, db_project):
        project = str(db_project.id)
        trace_id = _single_turn(test_db, test_org_id, project, reported=[LOOKUP, REFUND])

        assert _get(authenticated_client, trace_id, project).json()["tool_calls"] == [
            LOOKUP,
            REFUND,
        ]

    def test_a_call_recorded_and_reported_counts_once(
        self, authenticated_client, test_db, test_org_id, db_project
    ):
        project = str(db_project.id)
        trace_id = _single_turn(test_db, test_org_id, project, recorded=[LOOKUP], reported=[LOOKUP])

        assert _get(authenticated_client, trace_id, project).json()["tool_calls"] == [LOOKUP]

    def test_a_conversation_has_calls_per_turn(
        self, authenticated_client, test_db, test_org_id, db_project
    ):
        project = str(db_project.id)
        trace_id = _conversation(test_db, test_org_id, project, [LOOKUP], [], [REFUND])

        body = _get(authenticated_client, trace_id, project).json()

        assert body["turns"] == 3
        assert body["per_turn"] == [[LOOKUP], [], [REFUND]]
        assert body["tool_calls"] == [LOOKUP, REFUND]

    def test_arguments_that_are_not_an_object_become_any(
        self, authenticated_client, test_db, test_org_id, db_project
    ):
        project = str(db_project.id)
        trace_id = _single_turn(
            test_db, test_org_id, project, reported=[{"name": "search", "arguments": "refunds"}]
        )

        assert _get(authenticated_client, trace_id, project).json()["tool_calls"] == [
            {"name": "search", "arguments": None}
        ]

    def test_an_unknown_trace(self, authenticated_client, db_project):
        response = _get(authenticated_client, uuid.uuid4().hex, str(db_project.id))

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_another_projects_trace_is_not_found_in_this_one(
        self, authenticated_client, test_db, test_org_id, authenticated_user_id, db_project
    ):
        other = create_project(
            test_db,
            {"name": f"Other {uuid.uuid4()}", "description": "isolation"},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        with as_project(test_db, other.id):
            trace_id = _single_turn(test_db, test_org_id, str(other.id), recorded=[LOOKUP])

        response = _get(authenticated_client, trace_id, str(db_project.id))

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_a_project_the_caller_cannot_enter_is_refused(self, authenticated_client):
        response = _get(authenticated_client, uuid.uuid4().hex, str(uuid.uuid4()))

        assert response.status_code == status.HTTP_403_FORBIDDEN

    def test_the_project_is_required(self, authenticated_client):
        response = authenticated_client.get(f"/telemetry/traces/{uuid.uuid4().hex}/tool_calls")

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def _saved(config):
    """The test configuration as an update stores it."""
    return validate_test_config_content(config)


def _strict(target):
    return ToolCallTrajectory(match="exact", arguments="exact", target=target)


@pytest.mark.integration
class TestCopiedCallsPassTheRule:
    """Copy a trace's calls into a test, then judge the same trace with the tool-calls rule
    in its strictest modes: it passes."""

    @pytest.mark.parametrize("keep_arguments", [True, False])
    def test_a_single_turn_trace(
        self, authenticated_client, test_db, test_org_id, db_project, keep_arguments
    ):
        project = str(db_project.id)
        trace_id = _single_turn(
            test_db, test_org_id, project, recorded=[LOOKUP, REFUND], reported=[LOOKUP, REFUND]
        )
        calls = _get(authenticated_client, trace_id, project).json()["tool_calls"]
        if not keep_arguments:
            calls = [{"name": call["name"]} for call in calls]
        config = _saved({"expected_tool_calls": calls})

        trace = stored_evaluation_trace(test_db, trace_id, test_org_id, project)
        result = _strict("run").evaluate(
            trace=trace, expectations=Expectations(tool_calls=expected_tool_calls(config))
        )

        assert result.details["is_successful"], result.details["reason"]

    @pytest.mark.parametrize("target", ["turn", "run"])
    def test_a_conversation(self, authenticated_client, test_db, test_org_id, db_project, target):
        project = str(db_project.id)
        trace_id = _conversation(test_db, test_org_id, project, [LOOKUP], [], [REFUND, LOOKUP])
        per_turn = _get(authenticated_client, trace_id, project).json()["per_turn"]
        config = _saved({"goal": "Get a refund", "expected_tool_calls_per_turn": per_turn})

        trace = stored_evaluation_trace(test_db, trace_id, test_org_id, project)
        expectations = Expectations(
            tool_calls=expected_tool_calls(config),
            tool_calls_per_turn=expected_tool_calls_per_turn(config),
        )
        result = _strict(target).evaluate(trace=trace, expectations=expectations)

        assert result.details["is_successful"], result.details["reason"]
