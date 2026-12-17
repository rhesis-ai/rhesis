"""What the CSV export, metric tuning and search read out of a stored output."""

import pytest

from rhesis.backend.app.services.metric_tuning.improve import _output_text
from rhesis.backend.app.services.test_output import search_text
from rhesis.backend.app.services.test_run import _response_text
from tests.backend.fixtures.outputs import conversation, failed, reply

ONE = reply("Paris", asked="Capital of France?").dumped()
TWO = conversation([("Hi", "Hello"), ("Book a room", "Booked")]).dumped()


@pytest.mark.unit
class TestTheCsvResponse:
    def test_one_reply_is_the_reply(self):
        assert _response_text(ONE) == "Paris"

    def test_a_conversation_is_its_transcript(self):
        text = _response_text(TWO)
        assert "Book a room" in text and "Booked" in text

    def test_an_error_is_its_message(self):
        assert _response_text(failed("No execution model").dumped()) == "No execution model"

    def test_nothing_stored_is_na(self):
        assert _response_text(None) == "N/A"


@pytest.mark.unit
class TestTheTuningCaseOutput:
    def test_one_reply_is_the_reply(self):
        assert _output_text(ONE) == "Paris"

    def test_a_conversation_is_its_transcript(self):
        assert "Booked" in _output_text(TWO)

    def test_an_unreadable_output_is_empty(self):
        assert _output_text({"response": "old shape"}) == ""


@pytest.mark.unit
def test_search_reads_every_sent_turn():
    text = search_text(TWO)
    assert all(word in text for word in ("Hi", "Hello", "Book a room", "Booked"))
