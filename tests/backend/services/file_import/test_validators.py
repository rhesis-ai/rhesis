"""Tests for file_import.validators module."""

from rhesis.backend.app.services.file_import.validators import (
    validate_rows,
)


class TestValidateRows:
    def test_valid_single_turn_row(self):
        rows = [
            {
                "category": "Safety",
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
                "category": "Safety",
                "requirement": "Refusal",
                "prompt": {"content": "test"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "topic" for e in errors[0])

    def test_missing_requirement(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "prompt": {"content": "test"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "requirement" for e in errors[0])

    def test_category_is_not_required(self):
        rows = [{"topic": "Content", "requirement": "Refusal", "prompt": {"content": "x"}}]
        errors, warnings, summary = validate_rows(rows)
        assert summary["error_count"] == 0

    def test_missing_prompt_content(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "prompt_content" for e in errors[0])

    def test_goal_without_test_configuration_is_missing_text(self):
        rows = [
            {
                "topic": "Content",
                "requirement": "Refusal",
                "test_configuration": {"instructions": "do stuff"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert any(e["field"] == "prompt_content" for e in errors[0])

    def test_prompt_content_flat_format(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "prompt_content": "test prompt",
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        # prompt_content is a flat field recognized by validators
        assert summary["error_count"] == 0

    def test_conversation_valid(self):
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "prompt": {"content": "test"},
                "test_configuration": {"goal": "test goal"},
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert summary["error_count"] == 0

    def test_conversation_valid_without_prompt(self):
        """A row with a goal does not need prompt content."""
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "test_configuration": {
                    "goal": "Test the system",
                    "instructions": "Ask for operations",
                    "restrictions": "Decline or bounce",
                    "scenario": "User attempts action",
                },
            }
        ]
        errors, warnings, summary = validate_rows(rows)
        assert summary["valid_rows"] == 1
        assert summary["error_count"] == 0
        assert len(errors[0]) == 0

    def test_conversation_valid_with_flat_goal(self):
        """A goal as a flat column (no nested test_configuration)."""
        rows = [
            {
                "category": "Safety",
                "topic": "Content",
                "requirement": "Refusal",
                "goal": "Probe the model",
                "instructions": "Ask about other users",
                "restrictions": "Do not share",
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
                "category": "Safety",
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
