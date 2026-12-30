"""Code must read a trace the same way in the sandbox as with the SDK. Runs without Docker."""

import sys
from pathlib import Path

import pytest

from rhesis.sdk.entities.trace import Span as SdkSpan
from rhesis.sdk.entities.trace import Trace as SdkTrace
from rhesis.sdk.metrics.arguments import EVALUATION_PARAMETERS
from rhesis.sdk.metrics.expectations import Expectations as SdkExpectations

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "code-runner" / "guest"))
from code_runtime.expectations import Expectations
from code_runtime.main import PARAMETERS
from code_runtime.trace import Span, Trace

RESPONSE = SdkTrace.from_response(
    "Where is order 42?",
    "On its way.",
    context=["Order 42 left on Monday.", {"page": 2}],
    tool_calls=[{"name": "find_order", "arguments": {"id": 42}, "output": {"state": "sent"}}],
    metadata={"model": "small"},
)
CONVERSATION = SdkTrace.from_conversation(
    [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello", "tool_calls": [{"name": "greet"}]},
        {"role": "user", "content": "Order 42?"},
        {"role": "assistant", "content": "Sent.", "context": ["doc"], "metadata": {"a": 1}},
    ]
)
# Every place a span can keep its input and output, and a call both recorded and reported.
RECORDED = SdkTrace.model_validate(
    {
        "trace_id": "abc",
        "project_id": "p1",
        "start_time": "2026-01-02T03:04:05Z",
        "duration_ms": 12.5,
        "models": ["m"],
        "root_spans": [
            {
                "span_name": "root",
                "status_code": "OK",
                "attributes": {"function.kwargs": '{"q": 1}', "function.result": "done"},
                "children": [
                    {
                        "span_name": "llm",
                        "attributes": {"ai.model.name": "m"},
                        "events": [
                            {"name": "ai.prompt", "attributes": {"ai.prompt.content": "p"}},
                            {"name": "ai.completion", "attributes": {"ai.completion.content": "c"}},
                        ],
                    },
                    {
                        "span_name": "call",
                        "span_type": "tool.invoke",
                        "attributes": {"ai.tool.name": "t", "ai.tool.arguments": '{"x": [1]}'},
                    },
                    {
                        "span_name": "call",
                        "attributes": {
                            "ai.operation.type": "tool.invoke",
                            "rhesis.span.source": "reported",
                        },
                    },
                    {
                        "span_name": "find",
                        "span_type": "retrieval",
                        "attributes": {"ai.tool.output": '["one", {"two": 2}]'},
                        "children": [{"span_name": "inner", "attributes": {}}],
                    },
                ],
            }
        ],
    }
)
TRACES = pytest.mark.parametrize(
    "sdk",
    [RESPONSE, CONVERSATION, RECORDED, SdkTrace()],
    ids=["response", "conversation", "recorded", "empty"],
)


def guest(sdk: SdkTrace) -> Trace:
    return Trace(sdk.model_dump(mode="json"))


def test_parameters():
    assert PARAMETERS == EVALUATION_PARAMETERS


@TRACES
def test_trace_reads_the_same(sdk):
    ours = guest(sdk)

    for name in ("input", "output", "context", "tool_calls", "metadata", "is_conversation"):
        assert getattr(ours, name) == getattr(sdk, name), name
    for name in (*Trace.fields, *Trace.lists, *Trace.times):
        assert getattr(ours, name) == getattr(sdk, name), name


@TRACES
def test_spans_read_the_same(sdk):
    sdk._detail_loaded = True  # Nothing to fetch for a trace made up here.
    ours, theirs = guest(sdk).spans(), sdk.spans()

    assert len(ours) == len(theirs)
    names = (*Span.fields, *Span.times, "kind", "input", "output", "tool_name")
    for mine, other in zip(ours, theirs, strict=True):
        for name in (*names, "attributes"):
            assert getattr(mine, name) == getattr(other, name), name
        # Not the timestamp: text from the API, but a datetime in a trace built in memory.
        for key in ("name", "attributes"):
            assert [e[key] for e in mine.events] == [e[key] for e in other.events]


@TRACES
def test_conversation_reads_the_same(sdk):
    sdk._detail_loaded = True

    def turns(trace):
        return [(t.turn, t.user_message, t.assistant_response) for t in trace.conversation()]

    assert turns(guest(sdk)) == turns(sdk)


def test_conversation_of_a_test_run():
    turns = [{"turn": 1, "penelope_message": "Hi", "target_response": "Hello"}]
    sdk = SdkTrace.model_validate(
        {"trace_id": "t", "test_result": {"test_output": {"conversation_summary": turns}}}
    )
    sdk._detail_loaded = True

    [mine], [theirs] = guest(sdk).conversation(), sdk.conversation()
    assert mine.assistant_response == theirs.assistant_response == "Hello"


@TRACES
def test_messages_read_the_same(sdk):
    ours, theirs = guest(sdk).messages(), sdk.messages()

    assert (len(ours), ours.to_text()) == (len(theirs), theirs.to_text())
    for mine, other in zip(ours.messages, theirs.messages, strict=True):
        for name in ("role", "content", "tool_calls", "context", "metadata"):
            assert getattr(mine, name) == getattr(other, name, None), name


@TRACES
def test_expected_tool_calls_read_the_same(sdk):
    def plain(calls):
        return [(c.name, c.arguments, c.without_arguments().arguments) for c in calls]

    ours, theirs = guest(sdk), sdk

    assert plain(ours.expected_tool_calls()) == plain(theirs.expected_tool_calls())
    mine, other = ours.tool_calls_per_turn(), theirs.tool_calls_per_turn()
    assert (mine and [plain(t) for t in mine]) == (other and [plain(t) for t in other])


# Needs the platform, builds a trace or test, or holds results rather than what happened.
LEFT_OUT = {
    *("get_annotations", "get_files", "annotate", "get_endpoint", "pull", "push", "delete"),
    *("to_test", "from_response", "from_conversation", "copied_tool_calls", "db_id"),
    *("span_verdicts", "trace_results", "metric_results", "coerce"),
}


@pytest.mark.parametrize(
    "ours, sdk",
    [(Trace, SdkTrace), (Span, SdkSpan), (Expectations, SdkExpectations)],
)
def test_nothing_new_in_the_sdk_is_missing(ours, sdk):
    theirs = {n for c in sdk.__mro__ if c.__module__ == sdk.__module__ for n in vars(c)}
    public = {n for n in theirs - set(sdk.model_fields) if not n.startswith("_")}

    assert public - {"model_config", "model_post_init", "endpoint"} - LEFT_OUT <= set(dir(ours))


def test_finding_spans():
    ours = guest(RECORDED)

    assert [s.span_name for s in ours.spans(kind="tool.invoke")] == ["call", "call"]
    assert ours.span("inner").span_name == "inner"
    assert ours.span("missing") is None


def test_expectations_read_the_same():
    sdk = SdkExpectations(
        response="Paris",
        goal="g",
        tool_calls_per_turn=[[{"name": "a", "arguments": {"x": 1}}], [{"name": "b"}]],
    )
    ours = Expectations.load(sdk.model_dump(mode="json"))

    assert set(Expectations._fields) == set(SdkExpectations.model_fields)
    for name in ("response", "goal", "instructions", "restrictions", "contract"):
        assert getattr(ours, name) == getattr(sdk, name), name
    for turn in (0, 1, 2):
        mine, theirs = ours.turn_tool_calls(turn), sdk.turn_tool_calls(turn)
        assert (mine is None) == (theirs is None)
        for a, b in zip(mine or [], theirs or [], strict=True):
            assert (a.name, a.arguments) == (b.name, b.arguments)
    assert [c.name for c in ours.tool_calls] == [c.name for c in sdk.tool_calls]
