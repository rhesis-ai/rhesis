"""The trace a metric reads: stored spans first, the run's unsaved spans until they are, and
one built from the response when there are neither."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from rhesis.telemetry.schemas import OTELSpan

from rhesis.backend.app.services.telemetry import evaluation_trace
from rhesis.backend.app.services.telemetry.evaluation_trace import (
    evaluation_trace_loader,
    load_evaluation_trace,
    trace_from_response,
    with_live_values,
    with_turn_texts,
)
from rhesis.backend.metrics.inputs import EvaluationInputs, ResponseTrace
from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE
from rhesis.sdk.spec import OutputTurn, TurnSource
from rhesis.sdk.telemetry.reported_spans import reported_spans

TRACE_ID = "a" * 32
ORG = "11111111-1111-1111-1111-111111111111"
PROJECT = "22222222-2222-2222-2222-222222222222"
START = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)


def _row(span_id, parent, name, offset, span_type="span", attributes=None):
    return SimpleNamespace(
        id=f"row-{span_id}",
        span_id=span_id,
        parent_span_id=parent,
        span_name=name,
        span_kind="INTERNAL",
        span_type=span_type,
        start_time=START + timedelta(seconds=offset),
        end_time=START + timedelta(seconds=offset + 1),
        status_code="OK",
        status_message=None,
        attributes=attributes or {},
        events=[],
    )


@contextmanager
def _session():
    yield object()


def _stored(rows):
    return (
        patch.object(evaluation_trace, "get_db_with_tenant_variables", lambda *a: _session()),
        patch.object(evaluation_trace, "get_trace_by_id", lambda *a, **k: rows),
    )


def test_stored_spans_become_the_tree_the_api_returns():
    rows = [
        _row("r" * 16, None, "function.endpoint_sdk_invoke", 0),
        _row("t" * 16, "r" * 16, "ai.tool.invoke", 2, "tool.invoke", {"ai.tool.name": "book"}),
        _row("l" * 16, "r" * 16, "ai.llm.invoke", 1, "llm.invoke"),
    ]
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        trace = load_evaluation_trace(TRACE_ID, ORG, PROJECT)

    assert [s.span_name for s in trace.spans()] == [
        "function.endpoint_sdk_invoke",
        "ai.llm.invoke",
        "ai.tool.invoke",
    ]
    assert [s.tool_name for s in trace.spans(kind="tool.invoke")] == ["book"]
    assert trace.spans()[0].id == "row-" + "r" * 16


def test_each_span_carries_its_cost_from_the_trace_enrichment():
    rows = [
        _row("r" * 16, None, "function.endpoint_sdk_invoke", 0),
        _row("l" * 16, "r" * 16, "ai.llm.invoke", 1, "llm.invoke"),
    ]
    enriched = {
        "costs": {"breakdown": [{"span_id": "l" * 16, "total_cost_usd": 0.012}]},
    }
    for row in rows:
        row.enriched_data = enriched
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        trace = load_evaluation_trace(TRACE_ID, ORG, PROJECT)

    costs = {s.span_name: s.cost_usd for s in trace.spans()}
    assert costs == {"function.endpoint_sdk_invoke": None, "ai.llm.invoke": 0.012}


def test_a_model_call_not_yet_priced_is_priced_when_read():
    call = {
        "ai.operation.type": "llm.invoke",
        "ai.model.name": "gpt-4o",
        "ai.llm.tokens.input": 1000,
        "ai.llm.tokens.output": 500,
    }
    rows = [
        _row("r" * 16, None, "function.endpoint_sdk_invoke", 0),
        _row("l" * 16, "r" * 16, "ai.llm.invoke", 1, "llm.invoke", call),
        _row("u" * 16, "r" * 16, "ai.llm.invoke", 2, "llm.invoke", {"ai.llm.tokens.input": 9}),
    ]
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        trace = load_evaluation_trace(TRACE_ID, ORG, PROJECT)

    priced, unnamed = trace.spans(kind="llm.invoke")
    assert priced.cost_usd and priced.cost_usd > 0
    assert unnamed.cost_usd is None


def test_before_a_batch_run_writes_its_spans_the_unsaved_ones_stand_in():
    invocation = OTELSpan(
        trace_id=TRACE_ID,
        span_id="b" * 16,
        project_id=PROJECT,
        span_name="function.endpoint_rest_invoke",
        start_time=START,
        end_time=START + timedelta(seconds=1),
        attributes={"rhesis.conversation.input": "Book a room"},
    )
    unsaved = [invocation, *reported_spans({"tool_calls": [{"name": "book"}]}, invocation)]

    db_patch, crud_patch = _stored([])
    with db_patch, crud_patch:
        trace = load_evaluation_trace(TRACE_ID, ORG, PROJECT, unsaved_spans=unsaved)

    [root] = trace.root_spans
    assert root.input == "Book a room"
    assert [child.tool_name for child in root.children] == ["book"]


def test_a_service_that_stored_first_still_nests_under_the_unsaved_invocation():
    """With traceparent, a service's spans can be stored before the invocation above them."""
    invocation = OTELSpan(
        trace_id=TRACE_ID,
        span_id="b" * 16,
        project_id=PROJECT,
        span_name="function.endpoint_rest_invoke",
        start_time=START,
        end_time=START + timedelta(seconds=3),
    )
    service_root = _row("c" * 16, "b" * 16, "ai.agent.invoke", 1, "agent.invoke")

    db_patch, crud_patch = _stored([service_root])
    with db_patch, crud_patch:
        trace = load_evaluation_trace(
            TRACE_ID, ORG, PROJECT, unsaved_spans=[invocation, _as_otel(service_root)]
        )

    [root] = trace.root_spans
    assert root.span_name == "function.endpoint_rest_invoke"
    assert [child.id for child in root.children] == ["row-" + "c" * 16]


def _as_otel(row):
    """The unsaved copy of a span that has since been stored."""
    return OTELSpan(
        trace_id=TRACE_ID,
        span_id=row.span_id,
        parent_span_id=row.parent_span_id,
        project_id=PROJECT,
        span_name=row.span_name,
        start_time=row.start_time,
        end_time=row.end_time,
    )


def test_reported_calls_fill_in_only_kinds_the_trace_lacks():
    rows = [
        _row("e" * 16, None, "function.endpoint_sdk_invoke", 0),
        _row("f" * 16, "e" * 16, "ai.tool.invoke", 1, "tool.invoke", {"ai.tool.name": "book"}),
    ]
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        trace = with_live_values(
            load_evaluation_trace(TRACE_ID, ORG, PROJECT),
            "Book",
            "Booked.",
            context=["Rooms from 90 EUR."],
            tool_calls=[{"name": "book"}],
        )

    assert [c["name"] for c in trace.tool_calls] == ["book"]
    assert trace.context == ["Rooms from 90 EUR."]


def test_a_trace_built_from_the_response_says_so():
    root = trace_from_response("Hi", "Hello").root_spans[0]

    assert root.attributes["rhesis.trace.source"] == "response"


def test_a_trace_read_from_another_project_is_looked_up_there():
    other = "33333333-3333-3333-3333-333333333333"
    seen = {}

    def fake_load(trace_id, organization_id, project_id, *args):
        seen["project"] = project_id

    with patch.object(evaluation_trace, "load_evaluation_trace", fake_load):
        evaluation_trace_loader({"trace_id": TRACE_ID, "trace_project_id": other}, ORG, PROJECT)()

    assert seen["project"] == other


def test_nothing_stored_and_nothing_unsaved_is_none():
    db_patch, crud_patch = _stored([])
    with db_patch, crud_patch:
        assert load_evaluation_trace(TRACE_ID, ORG, PROJECT) is None


def test_a_result_without_a_trace_id_has_no_loader():
    assert evaluation_trace_loader({"output": "Hi"}, ORG, PROJECT) is None
    assert evaluation_trace_loader({"trace_id": TRACE_ID}, ORG, None) is None


def test_with_nothing_stored_the_trace_is_built_from_the_response():
    trace = trace_from_response(
        "Refund order 7",
        "Refunded.",
        context=["Refunds within 30 days."],
        tool_calls=[{"name": "issue_refund", "arguments": {"order": 7}}],
        metadata={"model": "small"},
    )

    assert (trace.input, trace.output) == ("Refund order 7", "Refunded.")
    assert trace.context == ["Refunds within 30 days."]
    assert trace.tool_calls == [{"name": "issue_refund", "arguments": {"order": 7}, "output": None}]
    assert trace.metadata == {"model": "small"}


def test_a_bare_response_still_has_its_invocation_span():
    trace = trace_from_response("Hi", "Hello")

    assert [s.span_name for s in trace.spans()] == ["function.endpoint_invoke"]
    assert (trace.context, trace.tool_calls, trace.metadata) == ([], [], {})


def test_the_live_answer_replaces_the_stored_copy_which_is_cut_short():
    rows = [
        _row(
            "r" * 16,
            None,
            "function.endpoint_rest_invoke",
            0,
            attributes={"rhesis.conversation.output": "Long answ"},
        )
    ]
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        inputs = EvaluationInputs(
            trace=ResponseTrace(
                input="Explain",
                output="Long answer, in full.",
                loader=evaluation_trace_loader({"trace_id": TRACE_ID}, ORG, PROJECT),
            )
        )
        trace = inputs.load_trace()

    assert trace.trace_id == TRACE_ID
    assert trace.output == "Long answer, in full."


def test_a_trace_that_cannot_be_read_falls_back_to_the_response():
    def unreadable():
        raise RuntimeError("database gone")

    inputs = EvaluationInputs(
        trace=ResponseTrace(input="Hi", output="Hello", context=["Doc"], loader=unreadable)
    )

    assert (inputs.load_trace().output, inputs.load_trace().context) == ("Hello", ["Doc"])


def test_the_context_the_response_reported_wins_over_a_capped_recorded_retrieval():
    """A recorded retrieval keeps what fits the content cap; the response's context is whole."""
    rows = [
        _row("e" * 16, None, "function.endpoint_sdk_invoke", 0),
        _row("g" * 16, "e" * 16, "ai.retrieval", 1, "retrieval"),
    ]
    rows[1].events = [
        {
            "name": "ai.retrieval.results",
            "attributes": {"ai.completion.content": '["Rooms from 90"]'},
        }
    ]
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        trace = with_live_values(
            load_evaluation_trace(TRACE_ID, ORG, PROJECT),
            "Book",
            "Booked.",
            context=["Rooms from 90 EUR, breakfast included."],
        )

    assert trace.context == ["Rooms from 90 EUR, breakfast included."]


def _turn(span_id, offset, said, answered):
    attributes = {"rhesis.conversation.input": said, "rhesis.conversation.output": answered}
    return _row(span_id, None, "function.endpoint_invoke", offset, attributes=attributes)


def test_a_response_from_a_stored_conversation_keeps_only_its_own_turn():
    """Turns of a conversation share a trace id, so the stored trace can hold later turns."""
    rows = [_turn("a" * 16, 0, "Hi", "Hello"), _turn("b" * 16, 5, "Book", "Booked")]
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        trace = ResponseTrace(
            input="Hi",
            output="Hello",
            loader=evaluation_trace_loader({"trace_id": TRACE_ID}, ORG, PROJECT),
        ).load()

    assert [root.span_id for root in trace.root_spans] == ["a" * 16]
    assert not trace.is_conversation


def test_a_trace_built_from_the_response_has_no_duration():
    """Its times only order its spans; nothing was measured."""
    trace = trace_from_response("Hi", "Hello", tool_calls=[{"name": "book"}])

    assert [span.duration_ms for span in trace.spans()] == [None, None]


def test_a_stored_span_keeps_its_duration_and_a_reported_one_has_none():
    rows = [
        _row("r" * 16, None, "function.endpoint_rest_invoke", 0),
        _row("t" * 16, "r" * 16, "book", 0, "tool.invoke", {"rhesis.span.source": "reported"}),
    ]
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        trace = load_evaluation_trace(TRACE_ID, ORG, PROJECT)

    assert [span.duration_ms for span in trace.spans()] == [1000.0, None]


def _turns(*pairs, places=None):
    """The output's turns: each ``(input, reply)`` at its 0-based place."""
    return [
        OutputTurn(index=index, source=TurnSource.SCRIPT, input=said, reply=answered)
        for index, (said, answered) in zip(places or range(len(pairs)), pairs, strict=True)
    ]


def _stamped(span_id, offset, said, answered, stamp):
    row = _turn(span_id, offset, said, answered)
    row.attributes[TURN_INDEX_ATTRIBUTE] = stamp
    return row


def _read(rows, turns):
    db_patch, crud_patch = _stored(rows)
    with db_patch, crud_patch:
        return with_turn_texts(load_evaluation_trace(TRACE_ID, ORG, PROJECT), turns)


def test_a_multi_turn_test_reads_its_stored_turns_in_full():
    trace = _read(
        [_stamped("a" * 16, 0, "Hi", "Hel", 0), _stamped("b" * 16, 5, "Book a ro", "Booked", 1)],
        _turns(("Hi", "Hello, how can I help?"), ("Book a room for two", "Booked")),
    )

    assert [(m.role, m.content) for m in trace.messages().messages] == [
        ("user", "Hi"),
        ("assistant", "Hello, how can I help?"),
        ("user", "Book a room for two"),
        ("assistant", "Booked"),
    ]
    assert trace.root_spans[0].duration_ms == 1000.0


def test_a_turns_texts_go_on_the_root_with_its_stamp_whatever_the_count():
    # An output may list fewer turns than the trace has roots.
    trace = _read(
        [_stamped("a" * 16, 0, "Hi", "Hel", 0), _stamped("b" * 16, 5, "Bo", "Bk", 1)],
        _turns(("Book a room", "Booked for two"), places=[1]),
    )

    assert [(m.role, m.content) for m in trace.messages().messages] == [
        ("user", "Hi"),
        ("assistant", "Hel"),
        ("user", "Book a room"),
        ("assistant", "Booked for two"),
    ]


def test_one_turn_of_a_multi_turn_test_is_still_a_conversation():
    trace = _read([_stamped("a" * 16, 0, "Hi", "Hello", 0)], _turns(("Hi", "Hello")))

    assert trace.is_conversation


def test_a_failed_attempt_the_conversation_retried_is_left_out():
    failed = _stamped("a" * 16, 0, "Hi", "", 0)
    failed.status_code = "ERROR"

    trace = _read([failed, _stamped("b" * 16, 2, "Hi", "Hello", 0)], _turns(("Hi", "Hello")))

    assert [root.span_id for root in trace.root_spans] == ["b" * 16]
    assert trace.output == "Hello"


def test_unstamped_turns_keep_the_stored_texts():
    trace = _read([_turn("a" * 16, 0, "Hi", "Hel")], _turns(("Hi", "Hello")))

    assert trace.output == "Hel"
    assert trace.is_conversation
