"""The rules every test meets, whatever its shape."""

import dataclasses
import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from rhesis.sdk.metrics.base import MetricConfig
from rhesis.sdk.metrics.targets import Target, TargetKind
from rhesis.sdk.spec import (
    Expect,
    Facet,
    Simulation,
    TestMetric,
    TestSpec,
    Turn,
    TurnSource,
)
from rhesis.sdk.spec.examples import EXAMPLES, dumped, schema

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def _problem(**spec) -> str:
    with pytest.raises(ValidationError) as caught:
        TestSpec(**spec)
    return str(caught.value)


class TestEveryShapeIsATest:
    """Regenerate the fixture files from ``dumped()`` and ``schema()`` when a shape changes."""

    def test_the_fixture_file_holds_every_example(self):
        assert json.loads((FIXTURES / "test_shapes.json").read_text()) == dumped()

    @pytest.mark.parametrize("name", list(EXAMPLES))
    def test_each_fixture_reads_back_as_its_example(self, name):
        fixture = json.loads((FIXTURES / "test_shapes.json").read_text())[name]
        assert TestSpec.model_validate(fixture) == EXAMPLES[name]()

    def test_the_schema_file_matches_the_model(self):
        assert json.loads((FIXTURES / "test_spec.schema.json").read_text()) == schema()

    def test_facet_follows_the_simulation(self):
        assert EXAMPLES["script"]().facet == Facet.SCRIPTED
        assert EXAMPLES["opening_then_simulation"]().facet == Facet.SIMULATED

    def test_given_turns_are_not_sent(self):
        spec = EXAMPLES["given_history"]()
        assert spec.has_given_turns
        assert spec.sent_turns == [2]
        assert [turn.source for turn in spec.turns] == [
            TurnSource.GIVEN,
            TurnSource.GIVEN,
            TurnSource.SCRIPT,
        ]

    def test_a_tuning_case_sends_nothing(self):
        assert EXAMPLES["tuning_case"]().sent_turns == []


class TestRuleOneTurnsOrASimulation:
    def test_an_empty_test_is_refused(self):
        assert "at least one turn, or a simulation" in _problem()

    def test_a_simulation_needs_a_goal(self):
        assert "a simulation needs a goal" in _problem(simulation=Simulation())

    def test_given_history_then_a_simulation_is_allowed(self):
        TestSpec(
            turns=[Turn(input="Hi", reply="Hello, how can I help?")],
            simulation=Simulation(),
            expect=Expect(goal="Get a refund"),
        )

    def test_a_blank_goal_is_no_goal(self):
        assert "a simulation needs a goal" in _problem(
            simulation=Simulation(), expect=Expect(goal="   ")
        )


class TestRuleTwoGivenTurns:
    def test_a_given_turn_expects_nothing(self):
        problem = _problem(turns=[Turn(input="Hi", reply="Hello", expect=Expect(response="Hello"))])
        assert "turns[0]: a turn with a reply is given history" in problem

    def test_a_given_turn_can_carry_files(self):
        TestSpec(turns=[Turn(input="Here's my receipt", reply="Thanks", files=[uuid4()])])

    def test_an_input_is_kept_as_written(self):
        assert Turn(input=" .- \n").input == " .- \n"

    @pytest.mark.parametrize("blank", ["", " \n"])
    def test_a_blank_input_is_refused(self, blank):
        with pytest.raises(ValidationError):
            Turn(input=blank)

    def test_a_blank_reply_is_still_given_history(self):
        turn = Turn(input="Can I get a discount?", reply="  ")
        assert turn.is_given
        assert turn.reply == ""

    def test_given_turns_can_sit_anywhere(self):
        TestSpec(
            turns=[
                Turn(input="One"),
                Turn(input="Two", reply="Written reply"),
                Turn(input="Three", expect=Expect(response="Checked")),
            ]
        )


class TestRuleThreeFiles:
    def test_a_file_sits_on_one_turn(self):
        file_id = uuid4()
        problem = _problem(
            turns=[Turn(input="One", files=[file_id]), Turn(input="Two", files=[file_id])]
        )
        assert f"turns[1].files: file {file_id} is already on turns[0]" in problem


class TestRuleFourPlacement:
    def test_a_response_belongs_on_a_turn(self):
        problem = _problem(turns=[Turn(input="Hi")], expect=Expect(response="Hello"))
        assert "expect.response" in problem

    @pytest.mark.parametrize("field", ["goal", "restrictions"])
    def test_test_level_fields_stay_off_turns(self, field):
        problem = _problem(turns=[Turn(input="Hi", expect=Expect(**{field: "Something"}))])
        assert f"turns[0].expect: {field} belong" in problem

    def test_tool_calls_sit_on_either(self):
        TestSpec(
            turns=[Turn(input="Hi", expect=Expect(tool_calls=[{"name": "greet"}]))],
            expect=Expect(tool_calls=[{"name": "greet"}]),
        )

    def test_every_problem_is_named_at_once(self):
        problem = _problem(
            turns=[Turn(input="Hi", reply="Hello", expect=Expect(goal="x"))],
            expect=Expect(response="y"),
        )
        assert "expect.response" in problem
        assert "turns[0].expect: goal" in problem
        assert "turns[0]: a turn with a reply" in problem


class TestRuleFiveMetrics:
    def test_metric_names_differ(self):
        problem = _problem(
            turns=[Turn(input="Hi")],
            metrics=[
                TestMetric(name="Tone", class_name="NumericJudge"),
                TestMetric(name="tone", class_name="NumericJudge"),
            ],
        )
        assert "two metrics share a name" in problem

    def test_metric_ids_differ(self):
        metric = TestMetric(name="Tone", class_name="NumericJudge")
        problem = _problem(
            turns=[Turn(input="Hi")],
            metrics=[metric, metric.model_copy(update={"name": "Other"})],
        )
        assert "two metrics share an id" in problem

    def test_names_are_compared_trimmed(self):
        problem = _problem(
            turns=[Turn(input="Hi")],
            metrics=[
                TestMetric(name="Tone", class_name="NumericJudge"),
                TestMetric(name="Tone ", class_name="NumericJudge"),
            ],
        )
        assert "two metrics share a name" in problem

    def test_a_blank_name_is_refused(self):
        with pytest.raises(ValidationError):
            TestMetric(name=" ", class_name="NumericJudge")

    def test_a_test_metric_has_every_setting_a_metric_config_has(self):
        # A test metric's target travels with the test, so it never follows a saved target.
        config_fields = {f.name for f in dataclasses.fields(MetricConfig)} - {"saved_target"}
        assert set(TestMetric.model_fields) == config_fields

    def test_a_metric_builds_the_config_project_metrics_use(self):
        metric = TestMetric(
            name="Turn 2 stays friendly",
            class_name="NumericJudge",
            threshold=0.7,
            target=Target(on=TargetKind.TURN, where=[("rhesis.turn.index", "==", 1)]),
        )
        config = metric.to_metric_config()
        assert config.class_name == "NumericJudge"
        assert config.id == str(metric.id)
        assert config.target["on"] == "turn"
        assert config.target["where"][0]["field"] == "rhesis.turn.index"


class TestLimits:
    def test_min_turns_above_max_turns_is_refused(self):
        with pytest.raises(ValidationError, match="min_turns cannot be above"):
            Simulation(min_turns=9, max_turns=8)

    def test_turns_are_capped(self):
        with pytest.raises(ValidationError):
            TestSpec(turns=[Turn(input=str(i)) for i in range(51)])

    def test_no_turn_limit_means_the_default_and_survives_a_reload(self):
        spec = TestSpec(simulation=Simulation(max_turns=None), expect=Expect(goal="g"))
        again = TestSpec.model_validate(spec.model_dump(mode="json", exclude_none=True))
        assert again.simulation.max_turns == spec.simulation.max_turns == 10

    def test_unknown_fields_are_refused(self):
        with pytest.raises(ValidationError):
            TestSpec.model_validate({"turns": [{"input": "Hi", "prompt": "old"}]})
