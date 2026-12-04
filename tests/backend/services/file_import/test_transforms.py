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
        result = apply_mapping(rows, {"Question": "prompt_content", "Cat": "category"})
        assert result[0]["prompt_content"] == "hi"
        assert result[0]["category"] == "Safety"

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
        result = apply_mapping(rows, {"X": "category"})
        assert result[0]["category"] == "a"
        assert result[1]["category"] == "b"


# ── normalize_row ────────────────────────────────────────────────


class TestNormalizeRow:
    def test_flat_to_nested_prompt(self):
        row = {
            "prompt_content": "test prompt",
            "expected_response": "response",
            "language_code": "en",
            "category": "Safety",
        }
        result = normalize_row(row)
        assert result["prompt"] == {
            "content": "test prompt",
            "expected_response": "response",
            "language_code": "en",
        }
        assert "prompt_content" not in result
        assert "expected_response" not in result
        assert "language_code" not in result

    def test_already_nested_prompt_unchanged(self):
        row = {"prompt": {"content": "already nested"}, "category": "Safety"}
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
        row = {"prompt_content": {"content": "actual text"}, "category": "Safety"}
        result = normalize_row(row)
        assert result["prompt"]["content"] == "actual text"
        assert isinstance(result["prompt"]["content"], str)

    def test_double_nested_prompt_flattened(self):
        row = {
            "prompt": {"content": {"content": "deep text", "language_code": "fr"}},
            "category": "Safety",
        }
        result = normalize_row(row)
        assert result["prompt"]["content"] == "deep text"
        assert result["prompt"]["language_code"] == "fr"

    def test_test_type_column_is_dropped(self):
        result = normalize_row({"prompt_content": "x", "test_type": "Multi-Turn"})
        assert "test_type" not in result

    def test_category_becomes_the_first_level_of_the_topic(self):
        result = normalize_row({"category": "Safety", "topic": "Content"})
        assert result["topic"] == "Safety › Content"
        assert "category" not in result

    def test_category_goes_before_a_listed_topic(self):
        result = normalize_row({"category": "Safety", "topic": ["Content", "Hate"]})
        assert result["topic"] == "Safety › Content › Hate"

    def test_blank_category_leaves_the_topic(self):
        result = normalize_row({"category": "", "topic": "Content"})
        assert result["topic"] == "Content"

    def test_test_configuration_json_string_parsed(self):
        row = {
            "test_configuration": '{"goal": "Test", "instructions": "Do X"}',
        }
        result = normalize_row(row)
        assert result["test_configuration"] == {"goal": "Test", "instructions": "Do X"}

    def test_test_configuration_invalid_json_left_as_string(self):
        row = {"test_configuration": "not json"}
        result = normalize_row(row)
        assert result["test_configuration"] == "not json"


# ── has_goal ─────────────────────────────────────────────────────


class TestHasGoal:
    def test_flat_goal(self):
        assert has_goal({"goal": "Probe the model"})

    def test_nested_goal(self):
        assert has_goal({"test_configuration": {"goal": "Probe"}})

    def test_blank_or_missing_goal(self):
        assert not has_goal({"goal": "  ", "test_configuration": {"instructions": "x"}})
        assert not has_goal({"prompt": {"content": "hi"}})
