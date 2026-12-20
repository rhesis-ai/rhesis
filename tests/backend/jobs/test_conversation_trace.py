"""A multi-turn test is judged on the spans its conversation left, and on a trace built from its
stored turns only when there are none."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from rhesis.backend.app.services.telemetry import evaluation_trace
from rhesis.backend.jobs.execution.evaluation import conversation_trace
from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE, Span, Trace
from rhesis.sdk.spec import StopReason, TestOutput
from tests.backend.fixtures.outputs import conversation

TRACE_ID = "c" * 32
ORG = "11111111-1111-1111-1111-111111111111"
PROJECT = "22222222-2222-2222-2222-222222222222"
START = datetime(2026, 11, 27, 9, 0, tzinfo=timezone.utc)

TURNS = [("Hi", "Hello, how can I help?"), ("Book a room", "Booked for two.")]


def _output(**fields) -> TestOutput:
    return conversation(TURNS, **fields)


def _stored_conversation(stamped: bool = True) -> Trace:
    def turn(index: int, said: str, answered: str) -> Span:
        start = START + timedelta(seconds=10 * index)
        return Span(
            span_id=f"{index}" * 16,
            span_name="function.endpoint_rest_invoke",
            start_time=start,
            end_time=start + timedelta(seconds=2),
            duration_ms=2000.0,
            status_code="OK",
            attributes={
                "rhesis.conversation.input": said,
                "rhesis.conversation.output": answered,
                **({TURN_INDEX_ATTRIBUTE: index} if stamped else {}),
            },
        )

    return Trace(
        trace_id=TRACE_ID,
        project_id=PROJECT,
        root_spans=[turn(0, "Hi", "Hello, how"), turn(1, "Book a room", "Booked")],
    )


@pytest.mark.unit
class TestConversationTrace:
    def test_the_stored_spans_are_read_with_each_turn_in_full(self):
        seen = {}

        def load(trace_id, organization_id, project_id, *args):
            seen["trace_id"] = trace_id
            return _stored_conversation()

        with patch.object(evaluation_trace, "load_evaluation_trace", load):
            trace = conversation_trace(_output(trace_id=TRACE_ID), ORG, PROJECT)

        assert seen["trace_id"] == TRACE_ID
        assert trace.trace_id == TRACE_ID
        assert [m.content for m in trace.messages().messages] == [
            "Hi",
            "Hello, how can I help?",
            "Book a room",
            "Booked for two.",
        ]
        assert [root.duration_ms for root in trace.root_spans] == [2000.0, 2000.0]

    def test_unstamped_turns_keep_their_stored_texts(self):
        def load(*args):
            return _stored_conversation(stamped=False)

        with patch.object(evaluation_trace, "load_evaluation_trace", load):
            trace = conversation_trace(_output(trace_id=TRACE_ID), ORG, PROJECT)

        assert [m.content for m in trace.messages().messages][1] == "Hello, how"

    def test_without_spans_the_trace_is_built_from_the_turns_with_no_timing(self):
        trace = conversation_trace(_output(), ORG, PROJECT)

        assert len(trace.turns()) == 2
        assert [m.content for m in trace.messages().messages][-1] == "Booked for two."
        assert {span.duration_ms for span in trace.spans()} == {None}

    def test_a_trace_that_cannot_be_read_falls_back_to_the_turns(self):
        def unreadable(*args):
            raise RuntimeError("database gone")

        with patch.object(evaluation_trace, "load_evaluation_trace", unreadable):
            trace = conversation_trace(_output(trace_id=TRACE_ID), ORG, PROJECT)

        assert trace.trace_id != TRACE_ID
        assert len(trace.messages().messages) == 4

    def test_no_turns_is_nothing_to_judge(self):
        assert conversation_trace(TestOutput(stop_reason=StopReason.SCRIPT_ENDED)) is None
