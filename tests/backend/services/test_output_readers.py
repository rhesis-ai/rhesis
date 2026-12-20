"""What the CSV export, metric tuning and search read out of a stored output."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from rhesis.backend.app.services.test_output import search_text
from rhesis.backend.app.services.test_run import _response_text, get_test_results_for_test_run
from rhesis.sdk.spec import ErrorKind, StopReason, TurnSource
from tests.backend.fixtures.outputs import conversation, failed, reply

ONE = reply("Paris", asked="Capital of France?").dumped()
TWO = conversation([("Hi", "Hello"), ("Book a room", "Booked")]).dumped()


@pytest.mark.unit
class TestTheCsvResponse:
    def test_one_turn_is_its_transcript_too(self):
        assert _response_text(ONE) == "User: Capital of France?\nAssistant: Paris"

    def test_a_conversation_is_its_transcript(self):
        text = _response_text(TWO)
        assert "Book a room" in text and "Booked" in text

    def test_an_error_with_no_turn_is_its_message(self):
        assert _response_text(failed("No execution model").dumped()) == "Error: No execution model"

    def test_an_error_keeps_the_turns_before_it(self):
        stopped = conversation(
            [("Hi", "Hello"), ("Book", "Booked")],
            StopReason.ERROR,
            error=failed("Penelope stopped", ErrorKind.SIMULATION).error,
        )
        assert _response_text(stopped.dumped()).splitlines() == [
            "User: Hi",
            "Assistant: Hello",
            "User: Book",
            "Assistant: Booked",
            "Error: Penelope stopped",
        ]

    def test_nothing_stored_is_na(self):
        assert _response_text(None) == "N/A"


def _result(test_spec, output, metrics=None):
    return SimpleNamespace(
        id=uuid4(),
        test_id=uuid4(),
        test=None,
        test_spec=test_spec,
        test_output=output.dumped(),
        created_at=datetime.now(timezone.utc),
        metrics=metrics or {},
    )


def _export(*results):
    _module = "rhesis.backend.app.services.test_run"
    with (
        patch(f"{_module}.get_test_run", return_value=SimpleNamespace()),
        patch(f"{_module}.test_result_crud.get_test_results", return_value=list(results)),
        patch(
            f"{_module}.entries_by_test_result",
            return_value={r.id: r.metrics for r in results},
        ),
    ):
        return get_test_results_for_test_run(None, uuid4())


@pytest.mark.unit
class TestTheCsvExport:
    def test_a_scripted_result_asks_its_first_turn(self):
        output = conversation([("Hi", "Hello"), ("Book", "Booked")])
        spec = {"turns": [{"input": "Hi"}, {"input": "Book"}]}
        row = _export(_result(spec, output))[0]
        assert row["input"] == "Hi" and "Assistant: Booked" in row["response"]

    def test_a_given_history_asks_its_first_sent_turn(self):
        output = conversation([("Hi", "Hello")], source=TurnSource.GIVEN)
        sent = conversation([("Book", "Booked")]).turns[0].model_copy(update={"index": 1})
        output = output.model_copy(update={"turns": [*output.turns, sent]})
        spec = {"turns": [{"input": "Hi", "reply": "Hello"}, {"input": "Book"}]}
        row = _export(_result(spec, output))[0]
        assert row["input"] == "Book"
        assert "User (given): Hi" in row["response"]

    def test_a_simulated_result_asks_its_goal(self):
        output = conversation([("Hi", "Hello")], StopReason.GOAL_ACHIEVED, TurnSource.SIMULATED)
        spec = {"turns": [], "simulation": {"max_turns": 3}, "expect": {"goal": "Book a room"}}
        row = _export(_result(spec, output))[0]
        assert row["input"] == "Book a room"

    def test_every_metric_the_result_has_is_a_column(self):
        metrics = {
            "Accuracy": {"is_successful": True, "score": 0.9, "threshold": 0.5},
            "Goal Achievement": {"is_successful": False, "score": 0.1, "reason": "No room"},
        }
        row = _export(_result({"turns": [{"input": "Hi"}]}, reply("Hello"), metrics))[0]
        assert row["Accuracy"] == "Pass (0.9/0.5)"
        assert row["Goal Achievement"] == "Fail (0.1) - No room"


@pytest.mark.unit
def test_search_reads_every_sent_turn():
    text = search_text(TWO)
    assert all(word in text for word in ("Hi", "Hello", "Book a room", "Booked"))
