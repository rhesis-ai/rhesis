"""The rules every test meets, whatever its shape."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from rhesis.sdk.metrics.targets import Target, TargetKind
from rhesis.sdk.spec import (
    Expect,
    Facet,
    MetricResultKey,
    Simulation,
    TestMetric,
    TestSpec,
    Turn,
    TurnSource,
)
from rhesis.sdk.spec.examples import EXAMPLES, dumped

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "test_shapes.json"


def _problem(**spec) -> str:
    with pytest.raises(ValidationError) as caught:
        TestSpec(**spec)
    return str(caught.value)


class TestEveryShapeIsATest:
    @pytest.mark.parametrize("name", list(EXAMPLES))
    def test_each_example_round_trips_through_json(self, name):
        spec = EXAMPLES[name]()
        assert TestSpec.model_validate_json(spec.model_dump_json()) == spec

    def test_the_fixture_file_matches_the_examples(self):
        """Regenerate with ``json.dumps(dumped(), indent=2)`` when an example changes."""
        assert json.loads(FIXTURES.read_text()) == dumped()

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

    def test_a_simulation_with_a_goal_needs_no_turns(self):
        TestSpec(simulation=Simulation(), expect=Expect(goal="Get a refund"))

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

    def test_a_metric_keeps_its_id(self):
        metric = TestMetric(name="Tone", class_name="NumericJudge")
        again = TestMetric.model_validate(json.loads(metric.model_dump_json()))
        assert again.id == metric.id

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

    def test_unknown_fields_are_refused(self):
        with pytest.raises(ValidationError):
            TestSpec.model_validate({"turns": [{"input": "Hi", "prompt": "old"}]})


class TestResultKey:
    def test_live_scoring_has_no_run(self):
        key = MetricResultKey(metric_id=uuid4(), trace_id="a" * 32)
        assert key.test_run_id is None
        assert key.unit_index is None
