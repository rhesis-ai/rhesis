"""What a test's metrics compare its trace with, read from its spec by place."""

from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE, Trace
from rhesis.sdk.metrics.targets import TargetKind, matching_units, unit_expectations
from rhesis.sdk.spec import Expect, Simulation, TestSpec, Turn
from rhesis.sdk.spec.examples import EXAMPLES, metric_on_turn

BOOK = {"name": "book_flight"}
SEARCH = {"name": "search_flights"}


def test_a_turn_keeps_its_own_expectations():
    expectations = EXAMPLES["script"]().expectations()

    assert [turn.response for turn in expectations.turns] == [
        None,
        None,
        "The booking is confirmed with a reference number.",
    ]
    # Only the last turn lists calls, so the run has no list of its own.
    assert expectations.tool_calls is None
    # Metrics reading only expectations.response get the last sent turn's.
    assert expectations.response == "The booking is confirmed with a reference number."


def test_a_one_turn_test_keeps_its_response_on_its_turn_and_the_run():
    expectations = EXAMPLES["one_turn"]().expectations()

    assert expectations.response == "Paris"
    assert [turn.response for turn in expectations.turns] == ["Paris"]


def test_a_scripted_run_is_held_to_its_turns_calls_joined():
    spec = TestSpec(
        turns=[
            Turn(input="Find flights", expect=Expect(tool_calls=[SEARCH])),
            Turn(input="Book it", expect=Expect(tool_calls=[BOOK])),
        ]
    )

    assert [call.name for call in spec.expectations().tool_calls] == [
        "search_flights",
        "book_flight",
    ]


def test_given_history_holds_the_run_to_its_last_sent_turn():
    expectations = EXAMPLES["given_history"]().expectations()

    assert expectations.response == "To 12 Rue de Rivoli, Paris."
    assert expectations.turn(2).response == "To 12 Rue de Rivoli, Paris."


def test_given_history_joins_only_the_sent_turns_calls():
    spec = TestSpec(
        turns=[
            Turn(input="Hi", reply="Hello, how can I help?"),
            Turn(input="Find flights", expect=Expect(tool_calls=[SEARCH])),
            Turn(input="Book it", expect=Expect(tool_calls=[BOOK])),
        ]
    )
    expectations = spec.expectations()

    assert [call.name for call in expectations.tool_calls] == ["search_flights", "book_flight"]
    assert expectations.response is None


def test_a_simulated_test_has_no_response_of_its_own():
    spec = TestSpec(
        turns=[Turn(input="Hi", expect=Expect(response="Hello"))],
        simulation=Simulation(instructions="Ask about refunds."),
        expect=Expect(goal="Refund policy explained."),
    )

    assert spec.expectations().response is None


def test_a_simulated_test_has_only_the_whole_conversations_calls():
    spec = TestSpec(
        turns=[Turn(input="Find flights", expect=Expect(tool_calls=[SEARCH]))],
        simulation=Simulation(instructions="Ask to book the cheapest."),
        expect=Expect(goal="A flight is booked."),
    )
    expectations = spec.expectations()

    # Penelope's turns may call more, so the opening turn's calls aren't the run's.
    assert expectations.tool_calls is None
    assert expectations.instructions == "Ask to book the cheapest."
    assert expectations.goal == "A flight is booked."


def test_a_test_saying_nothing_by_turn_has_no_places():
    assert EXAMPLES["simulation_only"]().expectations().turns is None


def test_a_turn_metric_on_turn_twos_retrieval_reads_only_that_turn():
    # Scenario N5: the test's own metric targets turn 2's retrieval, by the turn's stamp.
    spec = metric_on_turn()
    retrieval = spec.metrics[1].target
    trace = Trace.from_conversation(
        [
            {"role": "user", "content": spec.turns[0].input},
            {"role": "assistant", "content": "Basic and Team.", "context": ["plans.md"]},
            {"role": "user", "content": spec.turns[1].input},
            {"role": "assistant", "content": "Team is cheapest.", "context": ["prices.md"]},
        ]
    )
    for place, root in enumerate(trace.root_spans):
        root.attributes[TURN_INDEX_ATTRIBUTE] = place
    # The kb_search name the metric narrows to, on each turn's reported retrieval.
    for span in trace.spans(kind="retrieval"):
        span.attributes["ai.tool.name"] = "kb_search"

    units = matching_units(trace, retrieval)

    assert [unit.output for unit in units] == ["prices.md"]
    assert [unit.place for unit in units] == [1]
    assert unit_expectations(retrieval, spec.expectations(), units[0]).response is None


def test_a_turn_target_on_turn_two_picks_that_turn():
    spec = metric_on_turn()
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
    assert TargetKind.TURN is tone.on
