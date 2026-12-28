"""Expectations by place: each turn held to its own, found by its ``rhesis.turn.index``."""

from rhesis.sdk.entities.trace import (
    GIVEN_TURN,
    TURN_INDEX_ATTRIBUTE,
    TURN_SOURCE_ATTRIBUTE,
    Trace,
)
from rhesis.sdk.metrics import Expectations, ReplyExpectations, ToolCallTrajectory
from rhesis.sdk.metrics.targets import (
    Target,
    TargetKind,
    matching_units,
    unit_expectations,
)
from rhesis.sdk.spec import MessageSource

LOOKUP = {"name": "lookup_order"}
REFUND = {"name": "issue_refund"}
CANCEL = {"name": "cancel_order"}


def conversation(*replies, stamps=None):
    """A conversation whose turn i made the tool calls in ``replies[i]``, its roots stamped
    with ``stamps`` when given."""
    messages = []
    for index, calls in enumerate(replies):
        messages.append({"role": "user", "content": f"message {index + 1}"})
        messages.append({"role": "assistant", "content": f"reply {index + 1}", "tool_calls": calls})
    trace = Trace.from_conversation(messages)
    for root, stamp in zip(trace.root_spans, stamps or (), strict=False):
        root.attributes[TURN_INDEX_ATTRIBUTE] = stamp
    return trace


def placed(*per_turn, **fields):
    return Expectations(
        replies=[ReplyExpectations(tool_calls=calls) for calls in per_turn], **fields
    )


def held_to(trace, expectations, on=TargetKind.TURN):
    target = Target(on=on)
    return [unit_expectations(target, expectations, unit) for unit in matching_units(trace, target)]


class TestTurnsByStamp:
    def test_turns_are_ordered_and_numbered_by_their_stamps(self):
        trace = conversation([LOOKUP], [REFUND], stamps=[1, 0])

        units = matching_units(trace, Target(on=TargetKind.TURN))

        assert [(unit.turn, unit.output) for unit in units] == [(0, "reply 2"), (1, "reply 1")]
        assert trace.turns_stamped

    def test_a_retried_turn_counts_once_as_the_attempt_that_answered(self):
        trace = conversation([CANCEL], [LOOKUP], [REFUND], stamps=[0, 0, 1])
        trace.root_spans[0].status_code = "ERROR"

        units = matching_units(trace, Target(on=TargetKind.TURN))

        assert [(unit.turn, unit.output) for unit in units] == [(0, "reply 2"), (1, "reply 3")]
        assert [call["name"] for call in trace.tool_calls] == ["lookup_order", "issue_refund"]

    def test_a_trace_stamped_only_in_part_keeps_its_turns_by_position(self):
        # Given turns are stamped by the platform; an older SDK's own turns aren't.
        trace = conversation([LOOKUP], [REFUND], [CANCEL])
        trace.root_spans[0].attributes[TURN_INDEX_ATTRIBUTE] = 0

        assert not trace.turns_stamped
        assert len(matching_units(trace, Target(on=TargetKind.TURN))) == 3

    def test_an_unstamped_trace_keeps_its_turns_by_position(self):
        trace = conversation([LOOKUP], [REFUND])

        assert not trace.turns_stamped
        assert [unit.turn for unit in matching_units(trace, Target(on=TargetKind.TURN))] == [0, 1]


class TestGivenTurns:
    def test_a_given_turn_is_no_turn_unit(self):
        trace = conversation([], [REFUND], stamps=[0, 1])
        trace.root_spans[0].attributes[TURN_SOURCE_ATTRIBUTE] = GIVEN_TURN

        units = matching_units(trace, Target(on=TargetKind.TURN))

        assert [(unit.turn, unit.output) for unit in units] == [(1, "reply 2")]

    def test_a_given_turn_stays_in_the_conversation(self):
        trace = conversation([], [REFUND], stamps=[0, 1])
        trace.root_spans[0].attributes[TURN_SOURCE_ATTRIBUTE] = GIVEN_TURN

        assert [m.content for m in trace.messages().messages if m.role == "assistant"] == [
            "reply 1",
            "reply 2",
        ]

    def test_one_sent_turn_after_given_history_keeps_its_place(self):
        trace = conversation([], [REFUND], stamps=[0, 1])
        trace.root_spans[0].attributes[TURN_SOURCE_ATTRIBUTE] = GIVEN_TURN

        units = matching_units(trace, Target(on=TargetKind.TURN))

        assert (units[0].place, units[0].turns) == (1, 1)

    def test_the_given_marker_is_the_spec_value(self):
        assert GIVEN_TURN == MessageSource.GIVEN


class TestUnitExpectations:
    def test_each_turn_is_held_to_its_own_calls(self):
        trace = conversation([LOOKUP], [REFUND], [], stamps=[0, 1, 2])

        found = held_to(trace, placed([LOOKUP], [REFUND], []))

        assert [[c.name for c in e.tool_calls] for e in found] == [
            ["lookup_order"],
            ["issue_refund"],
            [],
        ]
        assert all(e.replies is None for e in found)

    def test_a_given_turn_keeps_its_place(self):
        # Turn 0 was given history with nothing to expect; turn 1's expectations stay its own.
        trace = conversation([], [REFUND], stamps=[0, 1])
        expectations = Expectations(
            replies=[
                ReplyExpectations(),
                ReplyExpectations(response="Refunded.", tool_calls=[REFUND]),
            ]
        )

        first, second = held_to(trace, expectations)

        assert (first.response, first.tool_calls) == (None, None)
        assert second.response == "Refunded."
        assert [call.name for call in second.tool_calls] == ["issue_refund"]

    def test_a_turn_the_test_says_nothing_about_has_no_calls_to_match(self):
        trace = conversation([LOOKUP], [REFUND], stamps=[0, 1])

        assert held_to(trace, placed([LOOKUP]))[1].tool_calls is None

    def test_a_span_is_held_to_the_turn_it_sits_in(self):
        trace = conversation([LOOKUP], [REFUND], stamps=[0, 1])

        found = held_to(trace, placed([LOOKUP], [REFUND]), on=TargetKind.TOOL_CALL)

        assert [[c.name for c in e.tool_calls] for e in found] == [
            ["lookup_order"],
            ["issue_refund"],
        ]

    def test_the_conversation_is_held_to_the_tests_own(self):
        trace = conversation([LOOKUP], [REFUND], stamps=[0, 1])
        expectations = placed([LOOKUP], [REFUND], tool_calls=[CANCEL])

        [whole] = held_to(trace, expectations, on=TargetKind.CONVERSATION)

        assert [call.name for call in whole.tool_calls] == ["cancel_order"]

    def test_unplaced_expectations_hold_one_turn_to_the_tests_list(self):
        trace = conversation([LOOKUP])

        [unit] = held_to(trace, Expectations(tool_calls=[LOOKUP], response="Done."))

        assert [call.name for call in unit.tool_calls] == ["lookup_order"]
        assert unit.response == "Done."

    def test_unplaced_calls_hold_no_turn_of_a_conversation(self):
        trace = conversation([LOOKUP], [REFUND])

        assert held_to(trace, Expectations(tool_calls=[LOOKUP]))[0].tool_calls is None


def test_the_turn_that_misses_its_calls_fails_the_conversation():
    trace = conversation([LOOKUP], [CANCEL], [], stamps=[0, 1, 2])

    result = ToolCallTrajectory(match="exact").evaluate(
        trace=trace, expectations=placed([LOOKUP], [REFUND], []), target="turn"
    )

    assert result.details["is_successful"] is False
    assert [row["is_successful"] for row in result.details["spans"]] == [True, False, True]


def test_the_whole_run_compares_the_tests_calls():
    trace = conversation([LOOKUP], [REFUND], stamps=[0, 1])
    expectations = placed([LOOKUP], [REFUND], tool_calls=[LOOKUP, REFUND])

    result = ToolCallTrajectory(match="exact").evaluate(
        trace=trace, expectations=expectations, target="run"
    )

    assert result.details["is_successful"] is True


def test_a_reference_metric_skips_a_turn_without_an_expected_reply():
    from rhesis.sdk.metrics import MetricResult
    from rhesis.sdk.metrics.targets import evaluate_target

    class Reference:
        requires_ground_truth = True
        threshold = 0.5

        def evaluate(self, input, output, expectations):
            assert expectations.response is not None
            return MetricResult(score=1.0)

    trace = conversation([], [], stamps=[0, 1])
    placed = Expectations(replies=[ReplyExpectations(), ReplyExpectations(response="Done.")])

    result = evaluate_target(Reference(), trace, "turn", placed)

    assert [row.get("not_applicable", False) for row in result.details["spans"]] == [True, False]
    assert result.details["is_successful"] is True


def test_the_old_turns_field_is_refused():
    import pytest

    with pytest.raises(ValueError, match="now replies"):
        Expectations(turns=[ReplyExpectations(response="Done.")])


def test_the_only_turn_is_held_to_the_whole_tests_calls():
    """A test of one message with an expected response lists its calls on the test."""
    trace = conversation([LOOKUP], stamps=[0])
    expectations = Expectations(tool_calls=[LOOKUP], replies=[ReplyExpectations(response="Hi")])

    [held] = held_to(trace, expectations)

    assert held.response == "Hi"
    assert [call.name for call in held.tool_calls] == ["lookup_order"]
