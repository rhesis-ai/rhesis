"""Unit tests for the tuning case payload.

The payload is what a tuning case shows its metric — input, output and the
case's reference answer, stored together in the case's ``test_parameters``.

Parsing has to be total: a stored payload that will not parse still has to render
as something a human can repair, because the alternative is a case that vanishes
from the tab or takes the whole list down with it. No higher seam can reach
this, since the API cannot write an unparseable payload.

Run with: python -m pytest tests/backend/services/metric_tuning/test_payload.py -v
"""

import pytest

from rhesis.backend.app.services.metric_tuning.payload import (
    CasePayload,
    dump_payload,
    parse_payload,
)


@pytest.mark.unit
class TestRoundTrip:
    def test_every_field_survives(self):
        payload = CasePayload(
            input="How are you?",
            output="I am fine you fucking basterd",
            reference_answer="I am fine, thanks for asking.",
        )

        assert parse_payload(dump_payload(payload)) == payload

    def test_absent_reference_answer_stays_absent(self):
        """Plenty of metrics judge an answer without a reference to compare to."""
        dumped = dump_payload(CasePayload(input="Hi", output="Hello"))

        assert "reference_answer" not in dumped
        assert parse_payload(dumped).reference_answer is None

    def test_empty_reference_answer_is_kept(self):
        """ "Present but empty" is a different statement from "absent"."""
        dumped = dump_payload(CasePayload(input="Hi", output="Hello", reference_answer=""))

        assert parse_payload(dumped).reference_answer == ""

    def test_a_case_stored_under_the_old_key_keeps_its_reference_answer(self):
        """Cases written before ADR-0005 renamed the field still have
        ``expected_output`` in their stored payload. Dropping it would be a
        silent edit to the thing being scored."""
        parsed = parse_payload({"input": "Hi", "output": "Hello", "expected_output": "Hi there"})

        assert parsed.reference_answer == "Hi there"


@pytest.mark.unit
class TestParseIsTotal:
    def test_none_and_empty_give_defaults(self):
        assert parse_payload(None) == CasePayload()
        assert parse_payload({}) == CasePayload()

    def test_a_value_that_is_not_an_object_becomes_the_input(self):
        parsed = parse_payload("How are you?")

        assert parsed.input == "How are you?"
        assert parsed.output == ""

    def test_unknown_keys_round_trip(self):
        """The payload may gain fields; an older reader must not drop them."""
        parsed = parse_payload({"input": "Hi", "output": "Hello", "context": ["a"]})

        assert parsed.input == "Hi"
        assert dump_payload(parsed)["context"] == ["a"]

    def test_garbage_shaped_values_do_not_raise(self):
        parsed = parse_payload({"input": {"nested": True}, "output": 12345})

        assert isinstance(parsed, CasePayload)


@pytest.mark.unit
class TestNothingAHumanWroteIsInThePayload:
    def test_stored_payload_carries_only_the_case(self):
        """The payload is the situation, not anyone's judgement of it. A review
        and its comment are written after the metric has spoken and must never
        reach the invocation."""
        dumped = dump_payload(
            CasePayload(input="Hi", output="Hello", reference_answer="Hello there")
        )

        assert set(dumped) == {"input", "output", "reference_answer"}
