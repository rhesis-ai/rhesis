"""The spec service: old payloads read as a ``TestSpec``, and the spec written back as the old
fields for readers that haven't moved."""

import pytest

from rhesis.backend.app.services.test_spec import (
    SpecError,
    build_spec,
    legacy_configuration,
    legacy_prompt,
    legacy_test_type,
    spec_from_legacy,
    spec_from_payload,
)


class TestSpecFromLegacy:
    def test_prompt_becomes_one_turn(self):
        spec = spec_from_legacy(
            {"test_configuration": {"expected_tool_calls": [{"name": "lookup"}]}},
            {"content": "Hi", "expected_response": "Hello"},
        )

        assert spec.simulation is None
        assert spec.turns[0].input == "Hi"
        assert spec.turns[0].expect.response == "Hello"
        assert [call.name for call in spec.turns[0].expect.tool_calls] == ["lookup"]

    def test_goal_config_becomes_a_simulation(self):
        spec = spec_from_legacy(
            {"test_configuration": {"goal": "Book", "restrictions": "No", "max_turns": 4}}, None
        )

        assert spec.turns == []
        assert spec.simulation.max_turns == 4
        assert (spec.expect.goal, spec.expect.restrictions) == ("Book", "No")

    def test_per_turn_tool_calls_join_in_order(self):
        spec = spec_from_legacy(
            {
                "test_configuration": {
                    "goal": "g",
                    "expected_tool_calls_per_turn": [[{"name": "a"}], None, [{"name": "b"}]],
                }
            },
            None,
        )

        assert [call.name for call in spec.expect.tool_calls] == ["a", "b"]

    def test_multi_turn_type_without_goal_breaks_the_rules(self):
        with pytest.raises(SpecError, match="goal"):
            spec_from_legacy({"test_type": "Multi-Turn"}, None)

    def test_update_with_a_new_prompt_keeps_metrics_and_files(self):
        existing = build_spec(
            turns=[{"input": "Old", "files": ["11111111-1111-1111-1111-111111111111"]}],
            metrics=[{"name": "Own", "class_name": "NumericJudge"}],
        )

        spec = spec_from_legacy({}, {"content": "New"}, existing)

        assert spec.turns[0].input == "New"
        assert [str(f) for f in spec.turns[0].files] == ["11111111-1111-1111-1111-111111111111"]
        assert [metric.name for metric in spec.metrics] == ["Own"]

    def test_config_only_update_keeps_a_simulation(self):
        existing = build_spec(simulation={"max_turns": 3}, expect={"goal": "g"})

        spec = spec_from_legacy({"test_configuration": {"goal": "h"}}, None, existing)

        assert spec.expect.goal == "h"


class TestSpecFromPayload:
    def test_payload_without_shape_is_none(self):
        assert spec_from_payload({"priority": 1}, None) is None

    def test_new_fields_win_over_old(self):
        spec = spec_from_payload(
            {"turns": [{"input": "New"}], "test_configuration": {"goal": "g"}},
            {"content": "Old"},
        )

        assert spec.simulation is None
        assert spec.turns[0].input == "New"

    def test_left_out_fields_keep_their_stored_value(self):
        existing = build_spec(turns=[{"input": "Kept"}], simulation={}, expect={"goal": "g"})

        spec = spec_from_payload({"expect": {"goal": "h"}}, None, existing)

        assert spec.turns[0].input == "Kept"
        assert spec.simulation is not None
        assert spec.expect.goal == "h"

    def test_null_clears_a_simulation(self):
        existing = build_spec(turns=[{"input": "a"}], simulation={}, expect={"goal": "g"})

        spec = spec_from_payload({"simulation": None, "expect": None}, None, existing)

        assert spec.simulation is None
        assert spec.expect.goal is None


class TestLegacyFields:
    def test_scripted_spec(self):
        spec = build_spec(
            turns=[
                {"input": "Hi", "expect": {"response": "Hello", "tool_calls": [{"name": "a"}]}},
                {"input": "Bye"},
            ]
        )

        assert legacy_test_type(spec) == "Single-Turn"
        assert legacy_prompt(spec) == {"content": "Hi", "expected_response": "Hello"}
        assert legacy_configuration(spec) == {"expected_tool_calls": [{"name": "a"}]}

    def test_simulated_spec(self):
        spec = build_spec(
            turns=[{"input": "Hi"}],
            simulation={"max_turns": 5},
            expect={"goal": "g", "tool_calls": [{"name": "a"}]},
        )

        assert legacy_test_type(spec) == "Multi-Turn"
        assert legacy_prompt(spec) is None
        assert legacy_configuration(spec) == {
            "goal": "g",
            "max_turns": 5,
            "expected_tool_calls": [{"name": "a"}],
        }
