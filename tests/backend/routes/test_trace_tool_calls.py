"""A trace's tool calls as a test's expected tool calls, through the telemetry route."""

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import List, Optional
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi import status
from rhesis.telemetry.attributes import AIAttributes, AIEvents
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.schemas import SpanEvent, SpanKind, StatusCode

from rhesis.backend.app import models
from rhesis.backend.app.crud.project import create_project
from rhesis.backend.app.crud.telemetry import create_trace_spans
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.telemetry import evaluation_trace
from rhesis.backend.app.services.telemetry.evaluation_trace import (
    stored_evaluation_trace,
    with_live_values,
)
from rhesis.backend.app.services.test_spec import build_spec, spec_columns
from rhesis.backend.jobs.execution.evaluation import conversation_trace
from rhesis.backend.metrics.applicability import stated_expectations
from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE
from rhesis.sdk.metrics import ToolCallTrajectory
from rhesis.sdk.spec import MessageSource, StopReason, TestOutput
from rhesis.sdk.telemetry.reported_spans import reported_spans
from tests.backend.fixtures.outputs import conversation
from tests.backend.fixtures.rls import as_project

CONVERSATION_INPUT = ConversationContext.SpanAttributes.CONVERSATION_INPUT
TEST_RESULT_ATTRIBUTE = "rhesis.test.result_id"
LOOKUP = {"name": "lookup_order", "arguments": {"order_id": "ORD-1"}}
REFUND = {"name": "issue_refund", "arguments": {"order_id": "ORD-1", "amount": 40}}


@dataclass
class Turn:
    recorded: List[dict] = field(default_factory=list)
    reported: List[dict] = field(default_factory=list)
    failed: bool = False


def _root(trace_id, project_id, offset_s=0, turn=None, failed=False, result_id=None, stamp=None):
    start = datetime.now(timezone.utc) - timedelta(hours=1) + timedelta(seconds=offset_s)
    attributes = {AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_ENDPOINT_INVOKE}
    if turn is not None:
        attributes[CONVERSATION_INPUT] = f"message {turn}"
    if stamp is not None:
        attributes[TURN_INDEX_ATTRIBUTE] = stamp
    if result_id is not None:
        attributes[TEST_RESULT_ATTRIBUTE] = str(result_id)
    return OTELSpanCreate(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        project_id=project_id,
        environment="development",
        span_name="ai.endpoint.invoke",
        span_kind=SpanKind.SERVER,
        start_time=start,
        end_time=start + timedelta(seconds=2),
        status_code=StatusCode.ERROR if failed else StatusCode.OK,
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


def _children(root, recorded, reported):
    spans = [_recorded(root, call, 10 * (i + 1)) for i, call in enumerate(recorded)]
    return spans + (_reported(root, *reported) if reported else [])


def _store(db, org_id, spans):
    create_trace_spans(db, spans, organization_id=org_id)


def _get(client, trace_id, project_id):
    return client.get(f"/telemetry/traces/{trace_id}/tool_calls", params={"project_id": project_id})


def _single_turn(db, org_id, project_id, recorded=(), reported=()):
    trace_id = uuid.uuid4().hex
    root = _root(trace_id, project_id)
    _store(db, org_id, [root] + _children(root, recorded, reported))
    return trace_id


def _conversation(db, org_id, project_id, *turns: Turn, result_id: Optional[UUID] = None):
    trace_id = uuid.uuid4().hex
    spans = []
    place = 0
    for index, spec in enumerate(turns):
        # A failed attempt shares its stamp with the retry after it.
        root = _root(
            trace_id,
            project_id,
            offset_s=10 * index,
            turn=index + 1,
            failed=spec.failed,
            result_id=result_id,
            stamp=place,
        )
        place += 0 if spec.failed else 1
        spans += [root] + _children(root, spec.recorded, spec.reported)
    _store(db, org_id, spans)
    return trace_id


def _summary(answered: int) -> TestOutput:
    """A simulated conversation's output with ``answered`` turns."""
    turns = [(f"message {i + 1}", f"reply {i + 1}") for i in range(answered)]
    return conversation(turns, StopReason.MAX_MESSAGES, source=MessageSource.SIMULATED)


def _test_result(db, org_id, user_id, project, output: TestOutput) -> UUID:
    """A conversation's test result holding its messages."""
    result = models.TestResult(
        organization_id=UUID(org_id),
        user_id=UUID(user_id),
        project_id=project.id,
        test_output=output.dumped(),
    )
    db.add(result)
    db.flush()
    return result.id


@pytest.mark.integration
class TestTraceToolCallsRoute:
    def test_recorded_calls(self, authenticated_client, test_db, test_org_id, db_project):
        project = str(db_project.id)
        trace_id = _single_turn(test_db, test_org_id, project, recorded=[LOOKUP, REFUND])

        response = _get(authenticated_client, trace_id, project)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json() == {
            "tool_calls": [LOOKUP, REFUND],
            "per_turn": [[LOOKUP, REFUND]],
            "turns": 1,
        }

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
        trace_id = _conversation(
            test_db, test_org_id, project, Turn([LOOKUP]), Turn(), Turn([REFUND])
        )

        body = _get(authenticated_client, trace_id, project).json()

        assert body["turns"] == 3
        assert body["per_turn"] == [[LOOKUP], [], [REFUND]]
        assert body["tool_calls"] == [LOOKUP, REFUND]

    def test_recorded_calls_win_turn_by_turn(
        self, authenticated_client, test_db, test_org_id, db_project
    ):
        project = str(db_project.id)
        trace_id = _conversation(
            test_db,
            test_org_id,
            project,
            Turn(recorded=[LOOKUP], reported=[LOOKUP]),
            Turn(reported=[REFUND]),
        )

        body = _get(authenticated_client, trace_id, project).json()

        assert body["per_turn"] == [[LOOKUP], [REFUND]]
        assert body["tool_calls"] == [LOOKUP, REFUND]

    def test_a_retried_turn_is_left_out_as_evaluation_leaves_it_out(
        self, authenticated_client, test_db, test_org_id, authenticated_user_id, db_project
    ):
        project = str(db_project.id)
        result_id = _test_result(
            test_db, test_org_id, authenticated_user_id, db_project, _summary(2)
        )
        trace_id = _conversation(
            test_db,
            test_org_id,
            project,
            Turn([LOOKUP]),
            Turn([LOOKUP], failed=True),
            Turn([REFUND]),
            result_id=result_id,
        )

        body = _get(authenticated_client, trace_id, project).json()

        assert body["turns"] == 2
        assert body["per_turn"] == [[LOOKUP], [REFUND]]

    def test_a_simulated_test_that_ended_after_one_message_has_a_turn(
        self, authenticated_client, test_db, test_org_id, authenticated_user_id, db_project
    ):
        project = str(db_project.id)
        result_id = _test_result(
            test_db, test_org_id, authenticated_user_id, db_project, _summary(1)
        )
        trace_id = _conversation(test_db, test_org_id, project, Turn([LOOKUP]), result_id=result_id)

        assert _get(authenticated_client, trace_id, project).json()["per_turn"] == [[LOOKUP]]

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


def _saved(**spec):
    """The test as a save stores it: its columns, read back as evaluation reads them."""
    return SimpleNamespace(**spec_columns(build_spec(**spec)))


def _strict(target):
    return ToolCallTrajectory(match="exact", arguments="exact", target=target)


def _judged_conversation(db, trace_id, org_id, project, output: TestOutput):
    """The trace a conversation's evaluation judges: ``conversation_trace`` over the
    stored spans and the result's messages."""
    stored = stored_evaluation_trace(db, trace_id, org_id, project)
    with patch.object(evaluation_trace, "load_evaluation_trace", lambda *args: stored):
        return conversation_trace(output.model_copy(update={"trace_id": trace_id}), org_id, project)


@pytest.mark.integration
class TestCopiedCallsPassTheRule:
    """Copy a trace's calls into a test, then judge the trace the way the test's evaluation
    builds it with the tool-calls rule in its strictest modes: it passes."""

    @pytest.mark.parametrize("keep_arguments", [True, False])
    def test_a_single_turn_trace(
        self, authenticated_client, test_db, test_org_id, db_project, keep_arguments
    ):
        project = str(db_project.id)
        trace_id = _single_turn(
            test_db, test_org_id, project, recorded=[LOOKUP, REFUND], reported=[LOOKUP, REFUND]
        )
        calls = _get(authenticated_client, trace_id, project).json()["tool_calls"]
        assert calls == [LOOKUP, REFUND]
        if not keep_arguments:
            calls = [{"name": call["name"]} for call in calls]
        test = _saved(
            messages=[{"role": "user", "content": "Refund ORD-1"}],
            expect={"replies": [{"tool_calls": calls}]},
        )

        stored = stored_evaluation_trace(test_db, trace_id, test_org_id, project)
        judged = with_live_values(stored, "Refund ORD-1", "Done.", tool_calls=[LOOKUP, REFUND])
        result = _strict("run").evaluate(trace=judged, expectations=stated_expectations(test))

        assert result.details["is_successful"], result.details["reason"]

    @pytest.mark.parametrize("target", ["turn", "conversation", "run"])
    def test_a_conversation_with_mixed_and_retried_turns(
        self,
        authenticated_client,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_project,
        target,
    ):
        project = str(db_project.id)
        summary = _summary(3)
        result_id = _test_result(test_db, test_org_id, authenticated_user_id, db_project, summary)
        trace_id = _conversation(
            test_db,
            test_org_id,
            project,
            Turn(recorded=[LOOKUP], reported=[LOOKUP]),
            Turn([REFUND], failed=True),
            Turn(),
            Turn(reported=[REFUND, LOOKUP]),
            result_id=result_id,
        )
        per_turn = _get(authenticated_client, trace_id, project).json()["per_turn"]
        assert per_turn == [[LOOKUP], [], [REFUND, LOOKUP]]
        test = _saved(
            messages=[{"role": "user", "content": f"Message {i}"} for i in range(len(per_turn))],
            expect={"replies": [{"tool_calls": calls} for calls in per_turn]},
        )

        judged = _judged_conversation(test_db, trace_id, test_org_id, project, summary)
        result = _strict(target).evaluate(trace=judged, expectations=stated_expectations(test))

        assert result.details["is_successful"], result.details["reason"]
