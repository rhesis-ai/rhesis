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
from rhesis.sdk.spec import TestMetric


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

    def test_multi_turn_type_without_goal_names_the_old_field(self):
        with pytest.raises(SpecError, match=r"^test_configuration\.goal is required"):
            spec_from_legacy({"test_type": "Multi-Turn"}, None)

    def test_per_turn_calls_sent_alone_replace_the_stored_list(self):
        existing = build_spec(simulation={}, expect={"goal": "g", "tool_calls": [{"name": "a"}]})

        spec = spec_from_legacy(
            {
                "test_configuration": {
                    "expected_tool_calls_per_turn": [[{"name": "b"}], [{"name": "c"}]]
                }
            },
            None,
            existing,
        )

        assert [call.name for call in spec.expect.tool_calls] == ["b", "c"]
        assert spec.expect.goal == "g"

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

    def test_old_shape_update_keeps_what_it_cannot_express(self):
        existing = build_spec(
            turns=[{"input": "Hi"}, {"input": "Given", "reply": "Ok"}, {"input": "Last"}],
            simulation={"max_turns": 4},
            expect={"goal": "g", "restrictions": "r"},
        )

        spec = spec_from_legacy({}, {"content": "Hello"}, existing)

        assert [turn.input for turn in spec.turns] == ["Hello", "Given", "Last"]
        assert spec.turns[1].reply == "Ok"
        assert spec.simulation.max_turns == 4
        assert spec.expect.restrictions == "r"

    def test_partial_config_keeps_the_stored_values(self):
        existing = build_spec(simulation={"max_turns": 4}, expect={"goal": "g"})

        spec = spec_from_legacy({"test_configuration": {"max_turns": 6}}, None, existing)

        assert spec.simulation.max_turns == 6
        assert spec.expect.goal == "g"


class TestSpecFromPayload:
    def test_update_without_shape_is_none(self):
        assert spec_from_payload({"priority": 1}, None, build_spec(turns=[{"input": "a"}])) is None

    def test_create_without_shape_breaks_the_rules(self):
        with pytest.raises(SpecError):
            spec_from_payload({"priority": 1}, None)

    @pytest.mark.parametrize(
        "data",
        [
            {
                "turns": [{"input": "New"}],
                "test_type": "Multi-Turn",
                "test_configuration": {"goal": "g"},
            },
            {"turns": [{"input": "New"}], "prompt": {"content": "Old"}},
            {"expect": {"goal": "g"}, "test_type": "Single-Turn"},
        ],
    )
    def test_both_shapes_together_are_refused(self, data):
        # One would silently lose the other (a goal, a prompt).
        with pytest.raises(SpecError, match="old test shape"):
            spec_from_payload(data, data.get("prompt"))

    def test_an_unset_old_field_beside_the_new_shape_is_fine(self):
        spec = spec_from_payload(
            {"turns": [{"input": "New"}], "prompt": None, "test_type": None}, None
        )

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

    def test_metric_resent_without_id_keeps_its_id(self):
        existing = build_spec(
            turns=[{"input": "a"}], metrics=[{"name": "Own", "class_name": "NumericJudge"}]
        )

        spec = spec_from_payload(
            {"metrics": [TestMetric(name="own", class_name="NumericJudge")]},
            None,
            existing,
        )

        assert spec.metrics[0].id == existing.metrics[0].id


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
