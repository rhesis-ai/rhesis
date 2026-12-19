"""Unit tests for the tuning case payload.

The payload is what a tuning case shows its metric: a conversation whose last reply is
judged, with the case's reference answer and goal, stored as the test's turns, goal and
parameters.

Run with: python -m pytest tests/backend/services/metric_tuning/test_payload.py -v
"""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.services.metric_tuning.invoke import case_trace
from rhesis.backend.app.services.metric_tuning.payload import (
    CasePayload,
    CaseTurn,
    payload_of,
    stored_parameters,
    stored_turns,
)
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.spec import TurnSource

TWO_TURNS = CasePayload(
    turns=[CaseTurn(input="Hi", reply="Where to?"), CaseTurn(input="Rome", reply="Booked.")],
    reference_answer="Which dates?",
    goal="Book a trip to Rome",
)


def _stored(payload: CasePayload) -> SimpleNamespace:
    return SimpleNamespace(
        turns=stored_turns(payload),
        goal=payload.goal,
        test_parameters=stored_parameters(payload),
    )


def _metric(target: str) -> SimpleNamespace:
    return SimpleNamespace(target={"on": target})


@pytest.mark.unit
class TestRoundTrip:
    def test_every_field_survives(self):
        assert payload_of(_stored(TWO_TURNS)) == TWO_TURNS

    def test_the_turns_are_given_history_with_nothing_expected(self):
        """A test of given turns expects nothing of them, so the reference answer is kept
        in the parameters instead."""
        assert stored_turns(TWO_TURNS)[1] == {"input": "Rome", "reply": "Booked."}
        assert stored_parameters(TWO_TURNS) == {"reference_answer": "Which dates?"}

    def test_an_absent_reference_answer_stays_absent(self):
        """Plenty of metrics judge an answer without a reference to compare to."""
        payload = CasePayload(turns=[CaseTurn(input="Hi", reply="Hello")])

        assert stored_parameters(payload) is None
        assert payload_of(_stored(payload)).reference_answer is None

    def test_a_case_with_no_turns_reads_as_empty(self):
        payload = payload_of(SimpleNamespace(turns=None, goal=None, test_parameters=None))

        assert payload.turns == []
        assert payload.judged == CaseTurn(input="", reply="")


@pytest.mark.unit
class TestWhatTheMetricReads:
    def test_every_turn_is_sent_in_the_output(self):
        output = TWO_TURNS.output()

        assert [t.source for t in output.turns] == [TurnSource.SCRIPT] * 2
        assert output.turns[-1].reply == "Booked."

    def test_the_expectations_carry_the_reference_and_the_goal(self):
        expectations = TWO_TURNS.expectations()

        assert expectations.response == "Which dates?"
        assert expectations.goal == "Book a trip to Rome"

    def test_a_turn_metric_reads_the_last_turn(self):
        trace = case_trace(_metric("turn"), TWO_TURNS)

        assert isinstance(trace, ResponseTrace)
        assert (trace.input, trace.output) == ("Rome", "Booked.")

    @pytest.mark.parametrize("target", ["conversation", "run"])
    def test_a_conversation_metric_reads_every_turn(self, target):
        trace = case_trace(_metric(target), TWO_TURNS)

        assert isinstance(trace, Trace)
        assert len(trace.root_spans) == 2
