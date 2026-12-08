"""Tests for file_import.transforms module."""

from rhesis.backend.app.services.file_import.transforms import (
    apply_mapping,
    has_goal,
    normalize_row,
)

# ── apply_mapping ────────────────────────────────────────────────


class TestApplyMapping:
    def test_renames_columns(self):
        rows = [{"Question": "hi", "Cat": "Safety"}]
        result = apply_mapping(rows, {"Question": "input", "Cat": "topic"})
        assert result[0]["input"] == "hi"
        assert result[0]["topic"] == "Safety"

    def test_unmapped_keys_preserved(self):
        rows = [{"prompt": {"content": "hi"}, "extra": "val"}]
        result = apply_mapping(rows, {})
        assert result[0]["prompt"]["content"] == "hi"
        assert result[0]["extra"] == "val"

    def test_empty_mapping_returns_original(self):
        rows = [{"a": 1}]
        assert apply_mapping(rows, {}) == rows

    def test_multiple_rows(self):
        rows = [{"X": "a"}, {"X": "b"}]
        result = apply_mapping(rows, {"X": "topic"})
        assert result[0]["topic"] == "a"
        assert result[1]["topic"] == "b"


# ── normalize_row ────────────────────────────────────────────────


class TestNormalizeRow:
    def test_flat_to_nested_prompt(self):
        row = {
            "input": "test prompt",
            "expected_response": "response",
            "language_code": "en",
        }
        result = normalize_row(row)
        assert result["prompt"] == {
            "content": "test prompt",
            "expected_response": "response",
            "language_code": "en",
        }
        assert "input" not in result
        assert "expected_response" not in result
        assert "language_code" not in result

    def test_already_nested_prompt_unchanged(self):
        row = {"prompt": {"content": "already nested"}}
        result = normalize_row(row)
        assert result["prompt"]["content"] == "already nested"

    def test_flat_fields_merged_into_existing_prompt(self):
        row = {
            "prompt": {"content": "hello"},
            "expected_response": "world",
            "language_code": "de",
        }
        result = normalize_row(row)
        assert result["prompt"]["expected_response"] == "world"
        assert result["prompt"]["language_code"] == "de"

    def test_prompt_content_dict_unwrapped(self):
        row = {"input": {"content": "actual text"}}
        result = normalize_row(row)
        assert result["prompt"]["content"] == "actual text"
        assert isinstance(result["prompt"]["content"], str)

    def test_double_nested_prompt_flattened(self):
        row = {
            "prompt": {"content": {"content": "deep text", "language_code": "fr"}},
        }
        result = normalize_row(row)
        assert result["prompt"]["content"] == "deep text"
        assert result["prompt"]["language_code"] == "fr"

    def test_a_turns_cell_is_read_as_json(self):
        result = normalize_row({"turns": '[{"input": "Hi", "reply": "Hello"}]'})
        assert result["turns"] == [{"input": "Hi", "reply": "Hello"}]

    def test_a_turns_cell_that_is_a_count_reads_as_max_turns(self):
        result = normalize_row({"turns": "2-5"})
        assert "turns" not in result
        assert result["max_turns"] == "2-5"

    def test_a_turns_cell_that_is_not_json_is_kept_for_the_validator(self):
        assert normalize_row({"turns": "[not json"})["turns"] == "[not json"
        assert normalize_row({"turns": "Hi there"})["turns"] == "Hi there"

    def test_a_numeric_turns_cell_reads_as_max_turns(self):
        # Excel cells and JSON values arrive as numbers.
        result = normalize_row({"turns": 3})
        assert "turns" not in result
        assert result["max_turns"] == "3"

    def test_an_old_nested_configuration_is_read_flat(self):
        result = normalize_row(
            {"goal": "Flat wins", "test_configuration": '{"goal": "Nested", "max_turns": 4}'}
        )
        assert (result["goal"], result["max_turns"]) == ("Flat wins", 4)
        assert "test_configuration" not in result


# ── has_goal ─────────────────────────────────────────────────────


class TestHasGoal:
    def test_flat_goal(self):
        assert has_goal({"goal": "Probe the model"})

    def test_blank_or_missing_goal(self):
        assert not has_goal({"goal": "  ", "instructions": "x"})
        assert not has_goal({"prompt": {"content": "hi"}})
