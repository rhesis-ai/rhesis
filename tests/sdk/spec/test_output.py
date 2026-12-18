"""What a result stores about its run."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from rhesis.sdk.spec import (
    ErrorKind,
    OutputTurn,
    RunError,
    SimulationSummary,
    StopReason,
    TestOutput,
    TurnSource,
)
from rhesis.sdk.spec.examples import OUTPUTS, dumped_outputs

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


class TestFixtures:
    """Regenerate the fixtures from ``dumped_outputs()`` and the model's JSON Schema."""

    def test_the_fixture_file_holds_every_example(self):
        assert json.loads((FIXTURES / "test_outputs.json").read_text()) == dumped_outputs()

    def test_the_schema_file_matches_the_model(self):
        assert (
            json.loads((FIXTURES / "test_output.schema.json").read_text())
            == TestOutput.model_json_schema()
        )

    @pytest.mark.parametrize("name", list(OUTPUTS))
    def test_each_fixture_reads_back(self, name):
        fixture = json.loads((FIXTURES / "test_outputs.json").read_text())[name]
        assert TestOutput.model_validate(fixture) == OUTPUTS[name]()


class TestRules:
    def test_indexes_run_in_order(self):
        with pytest.raises(ValidationError, match="indexes"):
            TestOutput(
                turns=[OutputTurn(index=1, source=TurnSource.SCRIPT, input="Hi")],
                stop_reason=StopReason.SCRIPT_ENDED,
            )

    def test_an_error_stop_says_why(self):
        with pytest.raises(ValidationError, match="says why"):
            TestOutput(stop_reason=StopReason.ERROR)

    def test_the_failed_turn_exists(self):
        with pytest.raises(ValidationError, match="names no turn"):
            TestOutput(
                stop_reason=StopReason.ERROR,
                error=RunError(kind=ErrorKind.ENDPOINT, message="x", turn_index=0),
            )

    def test_unknown_keys_are_refused(self):
        with pytest.raises(ValidationError):
            TestOutput.model_validate({"stop_reason": "script_ended", "output": "Paris."})


class TestReading:
    def test_only_an_error_makes_it_unscoreable(self):
        assert OUTPUTS["one_turn_output"]().scoreable
        assert not OUTPUTS["failed_turn_output"]().scoreable
        assert not OUTPUTS["not_run_output"]().scoreable

    def test_the_failure_is_read_from_its_turn(self):
        failure = OUTPUTS["failed_turn_output"]().endpoint_failure()
        assert failure.status_code == 500

    def test_a_refusal_is_no_endpoint_failure(self):
        assert OUTPUTS["not_run_output"]().endpoint_failure() is None

    def test_given_turns_are_not_sent(self):
        output = OUTPUTS["given_history_output"]()
        assert [turn.index for turn in output.sent_turns] == [2]
        assert output.last_reply == "To 12 Rue de Rivoli, Paris."
        assert not output.single_reply

    def test_one_sent_turn_reads_as_a_single_reply(self):
        assert OUTPUTS["one_turn_output"]().single_reply
        assert not OUTPUTS["simulated_output"]().single_reply

    def test_a_simulation_that_sent_nothing_stays_a_conversation(self):
        turn = OutputTurn(index=0, source=TurnSource.SCRIPT, input="Hi", reply="Hello")
        output = TestOutput(
            turns=[turn], stop_reason=StopReason.MAX_TURNS, simulation=SimulationSummary()
        )
        assert not output.single_reply and output.is_conversation
        assert output.text().startswith("User: Hi")

    def test_one_reply_is_its_text(self):
        output = OUTPUTS["one_turn_output"]()
        assert not output.is_conversation and output.text() == output.last_reply

    def test_transcript_marks_given_turns(self):
        lines = OUTPUTS["given_history_output"]().transcript().splitlines()
        assert lines[0].startswith("User (given): ") and lines[1].startswith("Assistant (given): ")

    def test_only_a_simulated_turn_has_reasoning(self):
        turn = OutputTurn(index=0, source=TurnSource.SCRIPT, input="Hi", reasoning="why")
        with pytest.raises(ValidationError, match="reasoning"):
            TestOutput(turns=[turn], stop_reason=StopReason.SCRIPT_ENDED)

    def test_a_script_that_ended_simulated_nothing(self):
        with pytest.raises(ValidationError, match="simulation"):
            TestOutput(stop_reason=StopReason.SCRIPT_ENDED, simulation=SimulationSummary())

    def test_transcript_lists_every_turn(self):
        text = OUTPUTS["script_output"]().transcript()
        assert text.splitlines() == [
            "User: I want a refund.",
            "Assistant: Which order?",
            "User: ORD-123456",
            "Assistant: Refund issued.",
        ]
