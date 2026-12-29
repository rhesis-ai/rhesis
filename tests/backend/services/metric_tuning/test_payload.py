"""Unit tests for the tuning case payload.

The payload is what a tuning case shows its metric: a conversation whose last reply is
judged, with the case's reference answer and goal, stored as the test's messages, goal and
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
    stored_messages,
    stored_parameters,
)
from rhesis.sdk.metrics.targets import Target, TargetKind, matching_units
from rhesis.sdk.spec import MessageSource

TWO_EXCHANGES = CasePayload(
    turns=[CaseTurn(input="Hi", reply="Where to?"), CaseTurn(input="Rome", reply="Booked.")],
    reference_answer="Which dates?",
    goal="Book a trip to Rome",
)


def _stored(payload: CasePayload) -> SimpleNamespace:
    return SimpleNamespace(
        messages=stored_messages(payload),
        goal=payload.goal,
        test_parameters=stored_parameters(payload),
    )


@pytest.mark.unit
class TestRoundTrip:
    def test_every_field_survives(self):
        assert payload_of(_stored(TWO_EXCHANGES)) == TWO_EXCHANGES

    def test_the_messages_are_history_with_nothing_expected(self):
        """Written history expects nothing, so the reference answer is kept in the
        parameters instead."""
        assert stored_messages(TWO_EXCHANGES)[2:] == [
            {"role": "user", "content": "Rome"},
            {"role": "assistant", "content": "Booked."},
        ]
        assert stored_parameters(TWO_EXCHANGES) == {"reference_answer": "Which dates?"}

    def test_an_absent_reference_answer_stays_absent(self):
        """Plenty of metrics judge an answer without a reference to compare to."""
        payload = CasePayload(turns=[CaseTurn(input="Hi", reply="Hello")])

        assert stored_parameters(payload) is None
        assert payload_of(_stored(payload)).reference_answer is None

    def test_a_case_with_no_messages_reads_as_empty(self):
        payload = payload_of(SimpleNamespace(messages=None, goal=None, test_parameters=None))

        assert payload.turns == []
        assert payload.judged == CaseTurn(input="", reply="")


@pytest.mark.unit
class TestWhatTheMetricReads:
    def test_every_message_is_sent_in_the_output(self):
        output = TWO_EXCHANGES.output()

        assert [m.source for m in output.messages] == [MessageSource.SCRIPT] * 4
        assert output.messages[-1].content == "Booked."

    def test_the_expectations_carry_the_reference_and_the_goal(self):
        expectations = TWO_EXCHANGES.expectations()

        assert expectations.response == "Which dates?"
        assert expectations.goal == "Book a trip to Rome"

    def test_a_turn_metric_reads_the_last_turn(self):
        units = matching_units(case_trace(TWO_EXCHANGES), Target(on=TargetKind.TURN))

        assert [(unit.input, unit.output) for unit in units] == [("Rome", "Booked.")]

    def test_a_whole_test_metric_reads_every_exchange_the_earlier_ones_as_history(self):
        turns = case_trace(TWO_EXCHANGES).turns()

        assert [(t.input, t.reply, t.given) for t in turns] == [
            ("Hi", "Where to?", True),
            ("Rome", "Booked.", False),
        ]
