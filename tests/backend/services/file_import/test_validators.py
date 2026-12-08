"""Tests for file_import.validators module."""

from rhesis.backend.app.services.file_import.validators import (
    validate_rows,
)


class TestValidateRows:
    def test_valid_single_turn_row(self):
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
                "prompt": {"content": "test prompt"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert summary["valid_rows"] == 1
        assert summary["error_count"] == 0
        assert summary["warning_count"] == 0
        assert len(errors[0]) == 0

    def test_missing_topic(self):
        rows = [
            {
                "requirement": "Refusal",
                "prompt": {"content": "test"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "topic" for e in errors[0])

    def test_missing_requirement(self):
        rows = [
            {
                "topic": "Content",
                "prompt": {"content": "test"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "requirement" for e in errors[0])

    def test_missing_input(self):
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "input" for e in errors[0])

    def test_instructions_without_a_goal_is_missing_text(self):
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
                "instructions": "do stuff",
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "input" for e in errors[0])

    def test_input_flat_format(self):
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
                "input": "test prompt",
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        # input is a flat field recognized by validators
        assert summary["error_count"] == 0

    def test_conversation_valid(self):
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
                "prompt": {"content": "test"},
                "goal": "test goal",
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert summary["error_count"] == 0

    def test_conversation_valid_without_prompt(self):
        """A row with a goal does not need prompt content."""
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
                "goal": "Test the system",
                "instructions": "Ask for operations",
                "restrictions": "Decline or bounce",
                "scenario": "User attempts action",
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert summary["valid_rows"] == 1
        assert summary["error_count"] == 0
        assert len(errors[0]) == 0

    def test_multiple_rows(self):
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
                "prompt": {"content": "ok"},
            },
            {
                "prompt": {"content": "missing fields"},
            },
        ]
        errors, warnings, summary = validate_rows(rows)
        assert summary["total_rows"] == 2
        assert summary["valid_rows"] == 1
        assert len(errors[0]) == 0  # first row is valid
        assert len(errors[1]) > 0  # second row has errors

    def test_empty_rows(self):
        errors, warnings, summary = validate_rows([])
        assert summary["total_rows"] == 0
        assert summary["valid_rows"] == 0
        assert summary["error_count"] == 0

    def test_empty_string_fields(self):
        rows = [
            {
                "category": "",
                "topic": "  ",
                "requirement": "Refusal",
                "prompt": {"content": "test"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert not any(e["field"] == "category" for e in errors[0])
        assert any(e["field"] == "topic" for e in errors[0])

    def test_turns_alone_make_a_valid_row(self):
        rows = [{"topic": "T", "requirement": "R", "turns": [{"input": "Hi"}]}]
        errors, _, summary = validate_rows(rows)
        assert summary["error_count"] == 0

    def test_turns_that_are_not_a_list_of_turns_are_a_row_error(self):
        rows = [{"topic": "T", "requirement": "R", "turns": "[not json"}]
        errors, _, _ = validate_rows(rows)
        assert any(e["field"] == "turns" and e["type"] == "invalid_turns" for e in errors[0])

    def test_a_bad_turn_is_named_by_its_place(self):
        rows = [{"topic": "T", "requirement": "R", "turns": [{"input": "Hi"}, {"reply": "x"}]}]
        errors, _, _ = validate_rows(rows)
        (error,) = [e for e in errors[0] if e["field"] == "turns"]
        assert error["message"].startswith("Turn 2")

    def test_a_given_turn_that_expects_something_is_a_row_error(self):
        turns = [{"input": "Hi", "reply": "Hello", "expect": {"response": "Hello"}}]
        rows = [{"topic": "T", "requirement": "R", "turns": turns}]
        errors, _, _ = validate_rows(rows)
        (error,) = [e for e in errors[0] if e["field"] == "turns"]
        assert "given history" in error["message"]

    def test_an_input_next_to_turns_is_a_warning(self):
        rows = [{"topic": "T", "requirement": "R", "turns": [{"input": "Hi"}], "input": "Ignored"}]
        errors, warnings, _ = validate_rows(rows)
        assert errors[0] == []
        assert [w["type"] for w in warnings[0]] == ["input_ignored"]
