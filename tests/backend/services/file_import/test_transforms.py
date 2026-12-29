"""Tests for file_import.transforms module."""

import pytest

from rhesis.backend.app.services.file_import.transforms import (
    apply_mapping,
    normalize_row,
    parse_turn_config,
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

    def test_skipped_columns_are_dropped(self):
        rows = [{"Question": "hi", "goal": "Get a refund"}]
        assert apply_mapping(rows, {"Question": "input", "goal": ""}) == [{"input": "hi"}]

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
    def test_flat_columns_stay_flat_for_the_sdk_reader(self):
        row = {"input": "Hi", "expected_response": "Hello", "language_code": "en"}
        assert normalize_row(row) == row

    def test_an_input_holding_an_old_prompt_object_is_read_as_the_prompt(self):
        result = normalize_row({"input": {"content": "Hi", "language_code": "fr"}})
        assert result == {"prompt": {"content": "Hi", "language_code": "fr"}}

    def test_a_messages_cell_is_read_as_json(self):
        result = normalize_row({"messages": '[{"role": "user", "content": "Hi"}]'})
        assert result["messages"] == [{"role": "user", "content": "Hi"}]

    @pytest.mark.parametrize("column", ["messages", "turns"])
    def test_a_cell_that_is_a_count_reads_as_max_messages(self, column):
        result = normalize_row({column: "2-5"})
        assert result == {"min_messages": 2, "max_messages": 5}

    def test_an_old_turns_cell_is_read_as_json(self):
        result = normalize_row({"turns": '[{"input": "Hi", "reply": "Hello"}]'})
        assert result["turns"] == [{"input": "Hi", "reply": "Hello"}]

    @pytest.mark.parametrize("column", ["messages", "turns"])
    def test_a_cell_that_is_not_json_is_kept_for_the_validator(self, column):
        assert normalize_row({column: "[not json"})[column] == "[not json"
        assert normalize_row({column: "Hi there"})[column] == "Hi there"

    @pytest.mark.parametrize("column", ["messages", "turns"])
    def test_a_numeric_cell_reads_as_max_messages(self, column):
        # Excel cells and JSON values arrive as numbers.
        assert normalize_row({column: 3}) == {"max_messages": 3}

    def test_old_limit_columns_read_as_message_limits(self):
        assert normalize_row({"min_turns": 2, "max_turns": 5}) == {
            "min_messages": 2,
            "max_messages": 5,
        }

    def test_one_number_of_messages_is_the_maximum_alone(self):
        assert normalize_row({"max_messages": "3 messages"}) == {"max_messages": 3}
        assert normalize_row({"max_messages": 4.0}) == {"max_messages": 4}

    def test_a_range_of_messages_sets_both_bounds(self):
        assert normalize_row({"max_messages": "2-5"}) == {"min_messages": 2, "max_messages": 5}

    def test_a_maximum_alone_sets_no_minimum(self):
        assert normalize_row({"max_messages": "max 5"}) == {"max_messages": 5}

    def test_a_minimum_column_wins_over_the_ranges(self):
        assert normalize_row({"min_messages": "1", "max_messages": "2-8"}) == {
            "min_messages": "1",
            "max_messages": 8,
        }

    def test_a_limit_that_isnt_a_count_is_left_for_the_validator(self):
        assert normalize_row({"max_messages": "lots"}) == {"max_messages": "lots"}

    def test_metadata_text_that_isnt_a_json_object_becomes_notes(self):
        assert normalize_row({"metadata": "From the pilot"})["metadata"] == {
            "notes": "From the pilot"
        }
        assert normalize_row({"metadata": "[1]"})["metadata"] == {"notes": "[1]"}
        assert normalize_row({"metadata": '{"owner": "qa"}'})["metadata"] == {"owner": "qa"}


# ── parse_turn_config ────────────────────────────────────────────


class TestParseTurnConfig:
    # Single integer → exact turn count (min == max)
    def test_single_integer(self):
        assert parse_turn_config("3") == (3, 3)

    def test_single_integer_with_spaces(self):
        assert parse_turn_config("  5  ") == (5, 5)

    def test_single_integer_with_turns_word(self):
        assert parse_turn_config("3 turns") == (3, 3)
        assert parse_turn_config("1 turn") == (1, 1)

    def test_single_integer_with_messages_word(self):
        assert parse_turn_config("3 messages") == (3, 3)

    # Range formats
    def test_hyphen_range(self):
        assert parse_turn_config("2-5") == (2, 5)

    def test_hyphen_range_with_spaces(self):
        assert parse_turn_config("2 - 5") == (2, 5)

    def test_em_dash_range(self):
        assert parse_turn_config("2–5") == (2, 5)

    def test_to_range(self):
        assert parse_turn_config("2 to 5") == (2, 5)

    def test_dot_dot_range(self):
        assert parse_turn_config("2..5") == (2, 5)

    # max-only formats
    def test_max_space(self):
        assert parse_turn_config("max 5") == (None, 5)

    def test_max_colon(self):
        assert parse_turn_config("max:5") == (None, 5)

    def test_max_equals(self):
        assert parse_turn_config("max=5") == (None, 5)

    # min-only formats
    def test_min_space(self):
        assert parse_turn_config("min 2") == (2, None)

    def test_min_colon(self):
        assert parse_turn_config("min:2") == (2, None)

    def test_min_equals(self):
        assert parse_turn_config("min=2") == (2, None)

    # Labelled pairs
    def test_min_max_comma(self):
        assert parse_turn_config("min 2, max 5") == (2, 5)

    def test_min_max_colon(self):
        assert parse_turn_config("min:2 max:5") == (2, 5)

    def test_min_max_equals(self):
        assert parse_turn_config("min=2, max=5") == (2, 5)

    # Case insensitive
    def test_case_insensitive(self):
        assert parse_turn_config("MAX 5") == (None, 5)
        assert parse_turn_config("Min:2") == (2, None)
        assert parse_turn_config("MIN 2, MAX 5") == (2, 5)

    # Unparseable
    def test_unparseable_returns_none(self):
        assert parse_turn_config("lots") is None
        assert parse_turn_config("") is None
        assert parse_turn_config("abc-def") is None
