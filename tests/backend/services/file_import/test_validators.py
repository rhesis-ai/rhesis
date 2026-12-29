"""Tests for file_import.validators module."""

from rhesis.backend.app.services.file_import.validators import RowIssue, validate_rows

FILE = "00000000-0000-4000-8000-0000000000f1"


def issues(row):
    errors, warnings, _ = validate_rows([row])
    return errors[0], warnings[0]


class TestValidateRows:
    def test_a_question_is_valid(self):
        errors, warnings, summary = validate_rows([{"topic": "Content", "input": "Hi"}])
        assert summary["valid_rows"] == 1
        assert summary["error_count"] == summary["warning_count"] == 0
        assert errors == [[]] and warnings == [[]]

    def test_an_old_nested_prompt_is_valid(self):
        assert issues({"topic": "Content", "prompt": {"content": "Hi"}}) == ([], [])

    def test_topic_is_required(self):
        errors, _ = issues({"requirement": "Refusal", "input": "Hi"})
        assert [(e["type"], e["field"]) for e in errors] == [
            (RowIssue.MISSING_REQUIRED.value, "topic")
        ]

    def test_a_blank_topic_is_missing(self):
        errors, _ = issues({"topic": "  ", "input": "Hi"})
        assert [e["field"] for e in errors] == ["topic"]

    def test_a_category_files_the_test_without_a_topic(self):
        assert issues({"category": "Safety", "input": "Hi"}) == ([], [])

    def test_requirement_is_optional(self):
        assert issues({"topic": "Content", "input": "Hi"}) == ([], [])

    def test_a_row_with_nothing_to_send_is_an_error(self):
        errors, _ = issues({"topic": "Content", "requirement": "Refusal"})
        (error,) = errors
        assert error["type"] == RowIssue.INVALID_TEST.value
        assert "at least one message, or a simulation" in error["message"]

    def test_instructions_alone_simulate_and_need_a_goal(self):
        errors, _ = issues({"topic": "Content", "instructions": "do stuff"})
        assert "a simulation needs a goal" in errors[0]["message"]

    def test_a_goal_with_simulation_fields_is_valid(self):
        row = {"topic": "C", "goal": "G", "instructions": "I", "restrictions": "R", "scenario": "S"}
        assert issues(row) == ([], [])

    def test_an_input_next_to_messages_is_an_error(self):
        errors, _ = issues(
            {"topic": "T", "messages": [{"role": "user", "content": "Hi"}], "input": "Also"}
        )
        assert [e["message"] for e in errors] == ["Pass input or messages, not both"]

    def test_an_old_test_configuration_that_isnt_an_object_is_an_error(self):
        errors, _ = issues({"topic": "T", "input": "Hi", "test_configuration": "[]"})
        assert errors[0]["message"] == "test_configuration must be a JSON object"

    def test_an_old_null_test_configuration_is_empty(self):
        assert issues({"topic": "T", "input": "Hi", "test_configuration": "null"}) == ([], [])

    def test_messages_that_arent_json_are_an_error(self):
        errors, _ = issues({"topic": "T", "messages": "[not json"})
        assert errors[0]["message"].startswith("messages isn't valid JSON")

    def test_history_that_expects_something_is_an_error(self):
        messages = [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "And?"},
        ]
        replies = [{"response": "Hello"}]
        errors, _ = issues({"topic": "T", "messages": messages, "expected_replies": replies})
        assert "user message 0 is history" in errors[0]["message"]

    def test_an_unread_column_is_a_warning(self):
        errors, warnings = issues({"topic": "T", "input": "Hi", "owner": "qa", "empty": ""})
        assert errors == []
        assert [(w["type"], w["field"]) for w in warnings] == [
            (RowIssue.UNREAD_COLUMN.value, "owner")
        ]
        assert warnings[0]["message"] == "Column owner isn't a test field and won't be imported"

    def test_message_files_are_a_warning(self):
        messages = [
            {"role": "user", "content": "Hi"},
            {"role": "user", "content": "Here", "files": [FILE]},
        ]
        errors, warnings = issues({"topic": "T", "messages": messages})
        assert errors == []
        assert [w["message"] for w in warnings] == [
            "Message 2 had files; attach them on the test page after import"
        ]

    def test_multiple_rows(self):
        rows = [{"topic": "Content", "input": "ok"}, {"input": "no topic"}]
        errors, _, summary = validate_rows(rows)
        assert summary["total_rows"] == 2
        assert summary["valid_rows"] == 1
        assert errors[0] == [] and errors[1] != []

    def test_empty_rows(self):
        _, _, summary = validate_rows([])
        assert summary["total_rows"] == summary["valid_rows"] == summary["error_count"] == 0
