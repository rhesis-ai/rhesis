"""Tests for file_import.mapping module."""

from rhesis.backend.app.services.file_import.mapping import (
    auto_map_columns,
    is_llm_available,
    llm_map_columns,
)

# ── auto_map_columns ─────────────────────────────────────────────


class TestAutoMapColumns:
    def test_exact_match(self):
        headers = ["topic", "requirement", "input", "messages"]
        result = auto_map_columns(headers)
        assert result["mapping"]["topic"] == "topic"
        assert result["mapping"]["requirement"] == "requirement"
        assert result["mapping"]["input"] == "input"
        assert result["mapping"]["messages"] == "messages"

    def test_alias_match(self):
        headers = ["question", "subject", "expected_output"]
        result = auto_map_columns(headers)
        assert result["mapping"].get("question") == "input"
        assert result["mapping"].get("subject") == "topic"
        assert result["mapping"].get("expected_output") == "expected_response"

    def test_an_old_prompt_content_column_maps_to_input(self):
        result = auto_map_columns(["prompt_content"])
        assert result["mapping"]["prompt_content"] == "input"

    def test_record_fields_are_targets(self):
        headers = ["category", "simulate", "expected_tool_calls", "metrics"]
        result = auto_map_columns(headers)
        assert result["mapping"] == {header: header for header in headers}

    def test_tool_call_and_simulation_aliases(self):
        result = auto_map_columns(["tool_calls", "simulated", "test_metrics"])
        assert result["mapping"] == {
            "tool_calls": "expected_tool_calls",
            "simulated": "simulate",
            "test_metrics": "metrics",
        }

    def test_case_insensitive_match(self):
        headers = ["TOPIC", "Prompt_Content"]
        result = auto_map_columns(headers)
        assert result["mapping"]["TOPIC"] == "topic"
        assert result["mapping"]["Prompt_Content"] == "input"

    def test_no_match(self):
        headers = ["xyz", "abc", "123"]
        result = auto_map_columns(headers)
        assert len(result["mapping"]) == 0
        assert result["confidence"] < 0.5

    def test_partial_match(self):
        headers = ["topic", "unknown_col", "prompt_content"]
        result = auto_map_columns(headers)
        assert "topic" in result["mapping"]
        assert "prompt_content" in result["mapping"]
        assert "unknown_col" not in result["mapping"]

    def test_confidence_full_match(self):
        headers = [
            "topic",
            "requirement",
            "prompt_content",
        ]
        result = auto_map_columns(headers)
        # High confidence when all required fields are matched
        assert result["confidence"] >= 0.7

    def test_requirement_is_not_needed_for_full_confidence(self):
        assert auto_map_columns(["topic", "input"])["confidence"] == 1.0

    def test_keys_the_sdk_reads_map_to_themselves(self):
        headers = ["simulation", "expect", "test_parameters", "origin"]
        assert auto_map_columns(headers)["mapping"] == {header: header for header in headers}

    def test_a_key_the_sdk_reads_doesnt_take_a_target_twice(self):
        mapping = auto_map_columns(["question", "input"])["mapping"]
        assert mapping == {"question": "input"}

    def test_confidence_low_match(self):
        headers = ["foo", "bar", "baz", "topic"]
        result = auto_map_columns(headers)
        # Lower confidence with minimal matches
        assert result["confidence"] < 0.7

    def test_empty_headers(self):
        result = auto_map_columns([])
        assert result["mapping"] == {}
        assert result["confidence"] == 0.0

    def test_unmatched_headers_reported(self):
        headers = ["topic", "unknown_col"]
        result = auto_map_columns(headers)
        assert "unknown_col" in result["unmatched_headers"]

    def test_unmatched_targets_reported(self):
        headers = ["goal"]
        result = auto_map_columns(headers)
        assert "topic" in result["unmatched_targets"]
        assert "requirement" in result["unmatched_targets"]

    def test_message_limits_exact_match(self):
        headers = ["topic", "requirement", "goal", "min_messages", "max_messages"]
        result = auto_map_columns(headers)
        assert result["mapping"].get("min_messages") == "min_messages"
        assert result["mapping"].get("max_messages") == "max_messages"

    def test_old_turn_limits_map_to_message_limits(self):
        headers = ["topic", "requirement", "goal", "min_turns", "max_turns"]
        result = auto_map_columns(headers)
        assert result["mapping"].get("min_turns") == "min_messages"
        assert result["mapping"].get("max_turns") == "max_messages"

    def test_turn_aliases(self):
        headers = ["minimum_turns", "maximum_turns"]
        result = auto_map_columns(headers)
        assert result["mapping"].get("minimum_turns") == "min_messages"
        assert result["mapping"].get("maximum_turns") == "max_messages"

    def test_turn_aliases_with_spaces(self):
        headers = ["min turns", "max turns"]
        result = auto_map_columns(headers)
        assert result["mapping"].get("min turns") == "min_messages"
        assert result["mapping"].get("max turns") == "max_messages"

    def test_turn_config_maps_to_max_messages(self):
        """'Turn Config' (from xlsx) should map to max_messages."""
        result = auto_map_columns(["Turn Config"])
        assert result["mapping"].get("Turn Config") == "max_messages"

    def test_turn_config_underscore_maps_to_max_messages(self):
        result = auto_map_columns(["turn_config"])
        assert result["mapping"].get("turn_config") == "max_messages"

    def test_an_old_turns_column_keeps_its_name(self):
        # The SDK reads it; a numeric cell still reads as max_messages: see normalize_row.
        result = auto_map_columns(["turns"])
        assert result["mapping"].get("turns") == "turns"

    def test_num_turns_alias_maps_to_max_messages(self):
        result = auto_map_columns(["num_turns"])
        assert result["mapping"].get("num_turns") == "max_messages"

    def test_number_of_turns_alias_maps_to_max_messages(self):
        result = auto_map_columns(["number of turns"])
        assert result["mapping"].get("number of turns") == "max_messages"


# ── is_llm_available ─────────────────────────────────────────────


class TestIsLlmAvailable:
    def test_no_db_no_user(self):
        assert is_llm_available() is False

    def test_none_db_and_user(self):
        assert is_llm_available(db=None, user=None) is False


# ── llm_map_columns fallback ─────────────────────────────────────


class TestLlmMapColumnsFallback:
    def test_falls_back_to_auto_when_no_llm(self):
        headers = ["topic", "prompt_content"]
        result = llm_map_columns(
            headers=headers,
            sample_rows=[{"topic": "Safety", "prompt_content": "test"}],
            db=None,
            user=None,
        )
        # Should fall back to auto_map_columns
        assert "mapping" in result
        assert result["mapping"].get("topic") == "topic"
