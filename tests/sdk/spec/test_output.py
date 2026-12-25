"""What a result stores about its run."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from rhesis.sdk.spec import (
    ErrorKind,
    MessageRole,
    MessageSource,
    OutputMessage,
    RunError,
    SimulationSummary,
    StopReason,
    TestOutput,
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


def message(role: MessageRole, place: int, source=MessageSource.SCRIPT, **more) -> OutputMessage:
    return OutputMessage(role=role, place=place, source=source, **more)


def user(place: int, **more) -> OutputMessage:
    return message(MessageRole.USER, place, content=more.pop("content", "Hi"), **more)


def reply(place: int, **more) -> OutputMessage:
    return message(MessageRole.ASSISTANT, place, **more)


class TestRules:
    def test_places_run_in_order(self):
        with pytest.raises(ValidationError, match="places must run"):
            TestOutput(messages=[user(1), reply(1)], stop_reason=StopReason.SCRIPT_ENDED)

    def test_a_reply_follows_its_user_message(self):
        with pytest.raises(ValidationError, match="a reply follows the user message"):
            TestOutput(messages=[reply(0)], stop_reason=StopReason.SCRIPT_ENDED)
        with pytest.raises(ValidationError, match="a reply follows the user message"):
            TestOutput(messages=[user(0), user(1), reply(0)], stop_reason=StopReason.SCRIPT_ENDED)

    def test_a_user_message_without_a_reply_is_allowed(self):
        # The run stopped before the endpoint answered.
        TestOutput(messages=[user(0)], stop_reason=StopReason.TIMEOUT)

    def test_an_error_stop_says_why(self):
        with pytest.raises(ValidationError, match="says why"):
            TestOutput(stop_reason=StopReason.ERROR)

    def test_the_failed_place_exists(self):
        with pytest.raises(ValidationError, match="names no message"):
            TestOutput(
                stop_reason=StopReason.ERROR,
                error=RunError(kind=ErrorKind.ENDPOINT, message="x", place=0),
            )

    def test_only_a_reply_has_an_error(self):
        with pytest.raises(ValidationError, match="only a reply has an error"):
            TestOutput(
                messages=[user(0, error={"message": "boom"})], stop_reason=StopReason.SCRIPT_ENDED
            )

    def test_only_a_simulated_user_message_has_reasoning(self):
        with pytest.raises(ValidationError, match="reasoning"):
            TestOutput(messages=[user(0, reasoning="why")], stop_reason=StopReason.SCRIPT_ENDED)
        with pytest.raises(ValidationError, match="reasoning"):
            TestOutput(
                messages=[
                    user(0, source=MessageSource.SIMULATED),
                    reply(0, source=MessageSource.SIMULATED, reasoning="why"),
                ],
                stop_reason=StopReason.GOAL_ACHIEVED,
            )

    def test_a_script_that_ended_simulated_nothing(self):
        with pytest.raises(ValidationError, match="simulation"):
            TestOutput(stop_reason=StopReason.SCRIPT_ENDED, simulation=SimulationSummary())

    def test_unknown_keys_are_refused(self):
        with pytest.raises(ValidationError):
            TestOutput.model_validate({"stop_reason": "script_ended", "output": "Paris."})

    def test_the_old_turns_shape_is_refused(self):
        with pytest.raises(ValidationError):
            TestOutput.model_validate({"stop_reason": "script_ended", "turns": []})


class TestReading:
    def test_only_an_error_makes_it_unscoreable(self):
        assert OUTPUTS["one_message_output"]().scoreable
        assert not OUTPUTS["failed_reply_output"]().scoreable
        assert not OUTPUTS["not_run_output"]().scoreable

    def test_the_failure_is_read_from_its_reply(self):
        failure = OUTPUTS["failed_reply_output"]().endpoint_failure()
        assert failure.status_code == 500

    def test_a_refusal_is_no_endpoint_failure(self):
        assert OUTPUTS["not_run_output"]().endpoint_failure() is None

    def test_history_is_not_sent(self):
        output = OUTPUTS["given_history_output"]()
        assert [m.place for m in output.sent_replies] == [2]
        assert output.last_reply == "To 12 Rue de Rivoli, Paris."

    def test_replies_are_found_by_place(self):
        output = OUTPUTS["script_output"]()
        assert output.reply_to(1).content == "Refund issued."
        assert output.reply_to(5) is None
        assert [m.content for m in output.user_messages] == ["I want a refund.", "ORD-123456"]

    def test_one_message_reads_as_a_conversation_of_one_message(self):
        output = OUTPUTS["one_message_output"]()
        assert output.transcript().startswith("User: ")

    def test_transcript_marks_history(self):
        lines = OUTPUTS["given_history_output"]().transcript().splitlines()
        assert lines[0].startswith("User (history): ")
        assert lines[1].startswith("Assistant (history): ")

    def test_transcript_lists_every_message(self):
        text = OUTPUTS["script_output"]().transcript()
        assert text.splitlines() == [
            "User: I want a refund.",
            "Assistant: Which order?",
            "User: ORD-123456",
            "Assistant: Refund issued.",
        ]

    def test_dumped_leaves_out_what_is_unset(self):
        dumped = OUTPUTS["one_message_output"]().dumped()
        assert "error" not in dumped
        assert "reasoning" not in dumped["messages"][0]
