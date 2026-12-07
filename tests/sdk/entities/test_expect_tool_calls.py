"""Turning a trace's tool calls into a test's expected tool calls."""

from unittest.mock import patch

import pytest

from rhesis.sdk.entities import Prompt, Test
from rhesis.sdk.entities.trace import Span, Trace
from rhesis.sdk.enums import TestType
from rhesis.sdk.metrics import ToolCallTrajectory
from rhesis.sdk.metrics.expectations import Expectations, ExpectedToolCall, TurnExpectations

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


def turn(index, *children):
    return Span(
        span_name="endpoint.invoke",
        attributes={"rhesis.conversation.input": f"message {index}"},
        children=list(children),
    )


def mixed_conversation():
    """Turn 1 recorded its call and reported it too; turn 2 only reported its call."""
    return Trace(
        root_spans=[
            turn(
                1,
                tool("lookup_order", '{"order_id": "ORD-1"}'),
                tool("lookup_order", '{"order_id": "ORD-1"}', reported=True),
            ),
            turn(2, tool("issue_refund", '{"order_id": "ORD-1", "amount": 40}', reported=True)),
        ]
    )


def conversation(*replies):
    messages = []
    for index, calls in enumerate(replies):
        messages.append({"role": "user", "content": f"message {index + 1}"})
        messages.append({"role": "assistant", "content": f"reply {index + 1}", "tool_calls": calls})
    return Trace.from_conversation(messages)


def written(calls):
    return [call.model_dump(exclude_none=True) for call in calls]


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

        assert written(trace.expected_tool_calls()) == [LOOKUP, REFUND]
        assert trace.tool_calls_per_turn() is None

    def test_each_turn_has_its_own_calls(self):
        trace = conversation([LOOKUP], [], [REFUND])

        assert [written(turn) for turn in trace.tool_calls_per_turn()] == [[LOOKUP], [], [REFUND]]


class TestAConversationsToolCalls:
    """Recorded calls win over reported ones turn by turn, so a turn that only reported its
    calls keeps them although another turn recorded its own."""

    def test_the_whole_conversation_is_its_turns_joined(self):
        trace = mixed_conversation()

        assert [call["name"] for call in trace.tool_calls] == ["lookup_order", "issue_refund"]
        assert written(trace.expected_tool_calls()) == [LOOKUP, REFUND]

    def test_the_rule_sees_a_reported_only_turn(self):
        expectations = Expectations(tool_calls=[{"name": "lookup_order"}, {"name": "issue_refund"}])

        result = ToolCallTrajectory(match="exact").evaluate(
            trace=mixed_conversation(), expectations=expectations
        )

        assert result.details["is_successful"], result.details["reason"]

    def test_a_turn_with_a_recorded_call_counts_only_recorded_ones(self):
        # Reported calls have no id to tell a different call from a duplicate.
        trace = Trace(
            root_spans=[
                turn(1, tool("lookup_order", "{}"), tool("issue_refund", "{}", reported=True)),
                turn(2, tool("issue_refund", "{}", reported=True)),
            ]
        )

        assert [[c.name for c in t] for t in trace.tool_calls_per_turn()] == [
            ["lookup_order"],
            ["issue_refund"],
        ]

    def test_a_single_turn_still_prefers_its_recorded_calls(self):
        assert [call["name"] for call in recorded_and_reported().tool_calls] == ["lookup_order"]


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

    def test_a_test_without_a_goal_refuses_calls_after_the_first_turn(self):
        # Its calls would all land on its first turn.
        test = Test(prompt=Prompt(content="Refund ORD-1"), test_type=TestType.SINGLE_TURN)

        with pytest.raises(ValueError, match="after its first turn"):
            test.expect_tool_calls(conversation([LOOKUP], [REFUND]))

        assert test.test_configuration is None

    def test_a_test_without_a_goal_takes_a_conversation_with_calls_on_turn_one_only(self):
        test = Test(prompt=Prompt(content="Refund ORD-1"))

        test.expect_tool_calls(conversation([LOOKUP], []))

        assert test.model_dump()["test_configuration"] == {"expected_tool_calls": [LOOKUP]}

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

    def test_a_stored_trace_is_read_by_the_platform(self):
        test = Test(goal="Get a refund", test_type=TestType.MULTI_TURN)
        found = {"tool_calls": [LOOKUP, REFUND], "per_turn": [[LOOKUP], [REFUND]], "turns": 2}

        with patch("rhesis.sdk.entities.trace.APIClient") as client:
            client.return_value.send_request.return_value = found
            test.expect_tool_calls(Trace(trace_id="a" * 32, project_id="p-1"))

        request = client.return_value.send_request.call_args.kwargs
        assert request["url_params"] == f"{'a' * 32}/tool_calls"
        assert request["params"] == {"project_id": "p-1"}
        assert test.model_dump()["test_configuration"]["expected_tool_calls_per_turn"] == [
            [LOOKUP],
            [REFUND],
        ]


class TestTheRulePassesOnTheSameTrace:
    """Copied calls, saved on a test, are what the tool-calls rule compares, in its strictest
    modes. The copies are also checked against the calls written out."""

    def strict(self, target):
        return ToolCallTrajectory(match="exact", arguments="exact", target=target)

    def saved(self, test, trace):
        test.expect_tool_calls(trace)
        config = test.test_configuration
        per_turn = config.expected_tool_calls_per_turn
        if per_turn is None:
            return Expectations(tool_calls=config.expected_tool_calls)
        # As a scripted test's spec reads: each turn's calls by place, and the run their join.
        return Expectations(
            tool_calls=[call for calls in per_turn for call in calls],
            turns=[TurnExpectations(tool_calls=calls) for calls in per_turn],
        )

    def test_a_single_turn_trace(self):
        response = Trace.from_response("Refund ORD-1", "Done.", tool_calls=[LOOKUP, REFUND])
        for trace, calls in ((recorded_and_reported(), [LOOKUP]), (response, [LOOKUP, REFUND])):
            expectations = self.saved(Test(prompt=Prompt(content="Refund ORD-1")), trace)
            assert written(expectations.tool_calls) == calls

            result = self.strict("run").evaluate(trace=trace, expectations=expectations)

            assert result.details["is_successful"], result.details["reason"]

    def test_a_conversation_on_every_target(self):
        for trace, per_turn in (
            (conversation([LOOKUP], [], [REFUND, LOOKUP]), [[LOOKUP], [], [REFUND, LOOKUP]]),
            (mixed_conversation(), [[LOOKUP], [REFUND]]),
        ):
            expectations = self.saved(Test(goal="Get a refund"), trace)
            assert [written(turn.tool_calls) for turn in expectations.turns] == per_turn

            for target in ("turn", "conversation", "run"):
                result = self.strict(target).evaluate(trace=trace, expectations=expectations)

                assert result.details["is_successful"], (target, result.details["reason"])
