"""Turning a trace's tool calls into a test's expected tool calls."""

from rhesis.sdk.entities import Prompt, Test
from rhesis.sdk.entities.trace import Span, Trace
from rhesis.sdk.enums import TestType
from rhesis.sdk.metrics import ToolCallTrajectory
from rhesis.sdk.metrics.expectations import Expectations, ExpectedToolCall

LOOKUP = {"name": "lookup_order", "arguments": {"order_id": "ORD-1"}}
REFUND = {"name": "issue_refund", "arguments": {"order_id": "ORD-1", "amount": 40}}


def tool(name, arguments, reported=False):
    attributes = {
        "ai.operation.type": "tool.invoke",
        "ai.tool.name": name,
        "ai.tool.arguments": arguments,
    }
    if reported:
        attributes["rhesis.span.source"] = "reported"
    return Span(span_name=f"tool.{name}", attributes=attributes)


def recorded_and_reported():
    """One turn whose endpoint recorded its calls and also reported them in its response."""
    root = Span(
        span_name="endpoint.invoke",
        attributes={"rhesis.conversation.input": "Refund ORD-1"},
        children=[
            tool("lookup_order", '{"order_id": "ORD-1"}'),
            tool("lookup_order", '{"order_id": "ORD-1"}', reported=True),
        ],
    )
    return Trace(root_spans=[root])


def conversation(*replies):
    messages = []
    for index, calls in enumerate(replies):
        messages.append({"role": "user", "content": f"message {index + 1}"})
        messages.append({"role": "assistant", "content": f"reply {index + 1}", "tool_calls": calls})
    return Trace.from_conversation(messages)


class TestFromCall:
    def test_object_arguments_are_kept(self):
        call = ExpectedToolCall.from_call({"name": "lookup_order", "arguments": {"a": 1}})

        assert call == ExpectedToolCall(name="lookup_order", arguments={"a": 1})

    def test_arguments_that_are_not_an_object_become_any(self):
        assert ExpectedToolCall.from_call({"name": "t", "arguments": "not json"}).arguments is None
        assert ExpectedToolCall.from_call({"name": "t", "arguments": [1, 2]}).arguments is None

    def test_arguments_can_be_left_out(self):
        call = ExpectedToolCall.from_call({"name": "t", "arguments": {"a": 1}}, arguments=False)

        assert call.arguments is None


class TestTraceHelpers:
    def test_a_call_both_recorded_and_reported_counts_once(self):
        assert recorded_and_reported().expected_tool_calls() == [
            ExpectedToolCall(name="lookup_order", arguments={"order_id": "ORD-1"})
        ]

    def test_reported_calls_count_when_nothing_was_recorded(self):
        trace = Trace.from_response("Refund ORD-1", "Done.", tool_calls=[LOOKUP, REFUND])

        assert [call.name for call in trace.expected_tool_calls()] == [
            "lookup_order",
            "issue_refund",
        ]
        assert trace.tool_calls_per_turn() is None

    def test_each_turn_has_its_own_calls(self):
        trace = conversation([LOOKUP], [], [REFUND])

        per_turn = trace.tool_calls_per_turn()

        assert [[call.name for call in turn] for turn in per_turn] == [
            ["lookup_order"],
            [],
            ["issue_refund"],
        ]
        assert per_turn[2][0].arguments == {"order_id": "ORD-1", "amount": 40}


class TestExpectToolCalls:
    def test_a_single_turn_test_gets_one_list(self):
        test = Test(prompt=Prompt(content="Refund ORD-1"), test_type=TestType.SINGLE_TURN)
        trace = Trace.from_response("Refund ORD-1", "Done.", tool_calls=[LOOKUP, REFUND])

        test.expect_tool_calls(trace)

        assert test.model_dump()["test_configuration"] == {"expected_tool_calls": [LOOKUP, REFUND]}

    def test_arguments_can_be_dropped(self):
        test = Test(prompt=Prompt(content="Refund ORD-1"))
        trace = Trace.from_response("Refund ORD-1", "Done.", tool_calls=[LOOKUP])

        test.expect_tool_calls(trace, arguments=False)

        assert test.model_dump()["test_configuration"] == {
            "expected_tool_calls": [{"name": "lookup_order"}]
        }

    def test_a_multi_turn_test_gets_a_list_per_turn_and_keeps_its_goal(self):
        test = Test(goal="Get a refund", expected_tool_calls=[{"name": "old"}])

        test.expect_tool_calls(conversation([LOOKUP], [REFUND]))

        config = test.model_dump()["test_configuration"]
        assert config["goal"] == "Get a refund"
        assert "expected_tool_calls" not in config
        assert config["expected_tool_calls_per_turn"] == [[LOOKUP], [REFUND]]

    def test_a_multi_turn_test_with_a_single_turn_trace_gets_one_turn(self):
        test = Test(goal="Get a refund", test_type=TestType.MULTI_TURN)

        test.expect_tool_calls(Trace.from_response("Refund", "Done.", tool_calls=[LOOKUP]))

        assert test.model_dump()["test_configuration"]["expected_tool_calls_per_turn"] == [[LOOKUP]]


class TestTheRulePassesOnTheSameTrace:
    """Copied calls are what the tool-calls rule compares, in its strictest modes."""

    def strict(self, target):
        return ToolCallTrajectory(match="exact", arguments="exact", target=target)

    def test_a_single_turn_trace(self):
        for trace in (
            recorded_and_reported(),
            Trace.from_response("Refund ORD-1", "Done.", tool_calls=[LOOKUP, REFUND]),
        ):
            expectations = Expectations(tool_calls=trace.expected_tool_calls())

            result = self.strict("run").evaluate(trace=trace, expectations=expectations)

            assert result.details["is_successful"], result.details["reason"]

    def test_a_conversation_by_turn_and_as_a_whole(self):
        trace = conversation([LOOKUP], [], [REFUND, LOOKUP])
        expectations = Expectations(tool_calls_per_turn=trace.tool_calls_per_turn())

        for target in ("turn", "run"):
            result = self.strict(target).evaluate(trace=trace, expectations=expectations)

            assert result.details["is_successful"], (target, result.details["reason"])
