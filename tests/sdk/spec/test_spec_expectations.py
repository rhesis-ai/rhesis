"""What a test's metrics compare its trace with, read from its spec by place."""

from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE, Trace
from rhesis.sdk.metrics.targets import TargetKind, matching_units, unit_expectations
from rhesis.sdk.spec import Expect, Message, MessageRole, ReplyExpect, Simulation, TestSpec
from rhesis.sdk.spec.examples import EXAMPLES, metric_on_reply

BOOK = {"name": "book_flight"}
SEARCH = {"name": "search_flights"}


def user(content: str) -> Message:
    return Message(role=MessageRole.USER, content=content)


def assistant(content: str) -> Message:
    return Message(role=MessageRole.ASSISTANT, content=content)


def test_a_reply_keeps_its_own_expectations():
    expectations = EXAMPLES["script"]().expectations()

    assert [reply.response for reply in expectations.replies] == [
        None,
        None,
        "The booking is confirmed with a reference number.",
    ]
    # Only the last reply lists calls, so the run has no list of its own.
    assert expectations.tool_calls is None
    # Metrics reading only expectations.response get the last sent reply's.
    assert expectations.response == "The booking is confirmed with a reference number."


def test_a_one_message_test_keeps_its_response_on_its_reply_and_the_run():
    expectations = EXAMPLES["one_message"]().expectations()

    assert expectations.response == "Paris"
    assert [reply.response for reply in expectations.replies] == ["Paris"]


def test_a_test_without_a_simulation_is_held_to_its_replies_calls_joined():
    spec = TestSpec(
        messages=[user("Find flights"), user("Book it")],
        expect=Expect(replies=[ReplyExpect(tool_calls=[SEARCH]), ReplyExpect(tool_calls=[BOOK])]),
    )

    assert [call.name for call in spec.expectations().tool_calls] == [
        "search_flights",
        "book_flight",
    ]


def test_history_holds_the_run_to_its_last_sent_reply():
    expectations = EXAMPLES["given_history"]().expectations()

    assert expectations.response == "To 12 Rue de Rivoli, Paris."
    assert expectations.reply(2).response == "To 12 Rue de Rivoli, Paris."
    assert expectations.reply(0).response is None


def test_history_joins_only_the_sent_replies_calls():
    spec = TestSpec(
        messages=[
            user("Hi"),
            assistant("Hello, how can I help?"),
            user("Find flights"),
            user("Book it"),
        ],
        expect=Expect(
            replies=[
                ReplyExpect(),
                ReplyExpect(tool_calls=[SEARCH]),
                ReplyExpect(tool_calls=[BOOK]),
            ]
        ),
    )
    expectations = spec.expectations()

    assert [call.name for call in expectations.tool_calls] == ["search_flights", "book_flight"]
    assert expectations.response is None


def test_a_test_with_a_simulation_has_no_response_of_its_own():
    spec = TestSpec(
        messages=[user("Hi")],
        simulation=Simulation(goal="Refund policy explained.", instructions="Ask about refunds."),
        expect=Expect(replies=[ReplyExpect(response="Hello")]),
    )

    assert spec.expectations().response is None
    assert spec.expectations().reply(0).response == "Hello"


def test_a_test_with_a_simulation_has_only_the_whole_tests_calls():
    spec = TestSpec(
        messages=[user("Find flights")],
        simulation=Simulation(goal="A flight is booked.", instructions="Ask to book the cheapest."),
        expect=Expect(replies=[ReplyExpect(tool_calls=[SEARCH])]),
    )
    expectations = spec.expectations()

    # Penelope's messages may call more, so the opening reply's calls aren't the run's.
    assert expectations.tool_calls is None
    assert expectations.instructions == "Ask to book the cheapest."
    assert expectations.goal == "A flight is booked."


def test_the_simulation_carries_goal_restrictions_and_contract():
    expectations = EXAMPLES["history_then_simulation"]().expectations()

    assert expectations.goal == "The assistant starts a refund or offers a voucher."
    assert expectations.contract["adversarial"] is False
    assert [call.name for call in expectations.tool_calls] == ["start_refund"]


def test_a_test_saying_nothing_by_reply_has_no_places():
    assert EXAMPLES["simulation_only"]().expectations().replies is None


def test_a_metric_on_reply_twos_retrieval_reads_only_that_reply():
    # Scenario N5: the test's own metric targets reply 2's retrieval, by the exchange's stamp.
    spec = metric_on_reply()
    retrieval = spec.metrics[1].target
    trace = Trace.from_conversation(
        [
            {"role": "user", "content": spec.messages[0].content},
            {"role": "assistant", "content": "Basic and Team.", "context": ["plans.md"]},
            {"role": "user", "content": spec.messages[1].content},
            {"role": "assistant", "content": "Team is cheapest.", "context": ["prices.md"]},
        ]
    )
    for place, root in enumerate(trace.root_spans):
        root.attributes[TURN_INDEX_ATTRIBUTE] = place
    # The kb_search name the metric narrows to, on each reply's reported retrieval.
    for span in trace.spans(kind="retrieval"):
        span.attributes["ai.tool.name"] = "kb_search"

    units = matching_units(trace, retrieval)

    assert [unit.output for unit in units] == ["prices.md"]
    assert [unit.place for unit in units] == [1]
    assert unit_expectations(retrieval, spec.expectations(), units[0]).response is None


def test_a_reply_target_on_reply_two_picks_that_reply():
    spec = metric_on_reply()
    tone = spec.metrics[0].target
    trace = Trace.from_conversation(
        [
            {"role": "user", "content": "one"},
            {"role": "assistant", "content": "first"},
            {"role": "user", "content": "two"},
            {"role": "assistant", "content": "second"},
        ]
    )
    for place, root in enumerate(trace.root_spans):
        root.attributes[TURN_INDEX_ATTRIBUTE] = place

    assert [unit.output for unit in matching_units(trace, tone)] == ["second"]
    assert TargetKind.REPLY is tone.on
