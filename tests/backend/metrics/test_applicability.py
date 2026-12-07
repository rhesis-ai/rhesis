"""Which metrics apply to a test, by their target: what replaced metric_scope."""

from unittest.mock import MagicMock

import pytest

from rhesis.backend.jobs.execution.evaluation import conversation_trace
from rhesis.backend.metrics.applicability import applicable, applies, metric_target
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.sdk.metrics import Expectations, MetricConfig, TurnExpectations

CALLS = [{"name": "lookup_order"}]


def config(class_name="NumericJudge", target=None, **fields):
    return MetricConfig(
        class_name=class_name,
        backend="rhesis",
        name=fields.pop("name", class_name),
        score_type="numeric",
        target=target,
        **fields,
    )


def conversation(turns=2):
    return conversation_trace(
        {
            "conversation_summary": [
                {"penelope_message": f"Question {i}", "target_response": f"Answer {i}"}
                for i in range(turns)
            ]
        }
    )


@pytest.mark.unit
class TestMetricTarget:
    def test_the_stored_target_wins(self):
        assert metric_target(config(target="tool_call")) == "tool_call"
        assert metric_target({"config": {"target": {"on": "run"}}}) == "run"

    def test_without_one_the_class_default(self):
        assert metric_target(config()) == "turn"
        assert metric_target(config("ConversationalJudge")) == "conversation"
        assert metric_target({"class_name": "DeepEvalTurnRelevancy"}) == "conversation"
        assert metric_target(config("ToolCallTrajectory")) == "run"

    def test_unknown_when_neither_is_known(self):
        assert metric_target({"class_name": "my_code_metric", "backend": "sdk"}) is None
        assert metric_target(MagicMock()) is None


@pytest.mark.unit
class TestEveryTargetFitsEveryTest:
    """Whether a metric applies depends only on what the test expects, never on whether it
    is a conversation: a one-turn test is a conversation of one turn."""

    def test_expectations_still_count(self):
        trajectory = config("ToolCallTrajectory")

        assert not applies(trajectory, None)
        assert applies(trajectory, Expectations(tool_calls=CALLS))

    def test_a_turns_own_expectation_counts(self):
        trajectory = config("ToolCallTrajectory")
        placed = Expectations(turns=[TurnExpectations(), TurnExpectations(tool_calls=CALLS)])

        assert applies(trajectory, placed)

    def test_applicable_keeps_every_target(self):
        turn, whole = config(name="turn"), config("ConversationalJudge", name="whole")

        assert applicable([turn, whole], None) == [turn, whole]

    def test_a_conversation_metric_judges_one_response(self):
        response = ResponseTrace(input="Hi", output="Hello", tool_calls=CALLS)
        trajectory = config("ToolCallTrajectory", target="conversation", name="Trajectory")

        results = MetricEvaluator().evaluate([trajectory], response, Expectations(tool_calls=CALLS))

        assert results["Trajectory"]["is_successful"] is True

    def test_a_one_turn_conversation_metric_runs(self):
        trajectory = config("ToolCallTrajectory", target="conversation", name="Trajectory")

        results = MetricEvaluator().evaluate(
            [trajectory], conversation(turns=1), Expectations(tool_calls=[])
        )

        assert results["Trajectory"]["is_successful"] is True


@pytest.mark.unit
class TestTheGoalJudgeNeedsAGoal:
    """A test without a goal leaves Goal Achievement out, without a not-applicable result;
    a trace outside any test is still judged against the default goal."""

    def test_a_conversation_with_a_goal_takes_it(self):
        assert applies(config("GoalAchievementJudge"), Expectations(goal="Book"))

    def test_a_conversation_without_a_goal_leaves_it_out(self):
        goal = config("GoalAchievementJudge")

        assert not applies(goal, Expectations())
        results = MetricEvaluator().evaluate([goal], conversation(), Expectations())
        assert results == {}

    def test_a_production_trace_takes_it(self):
        assert applies(config("GoalAchievementJudge"), None)


@pytest.mark.unit
class TestAReferenceAnswerMetric:
    """A metric needing a reference answer applies only where some turn gives one."""

    def test_is_not_applicable_without_an_expected_response(self):
        reference = config(requires_ground_truth=True)

        assert not applies(reference, Expectations(goal="Book"))
        assert applies(reference, Expectations(turns=[TurnExpectations(response="Booked")]))

    def test_its_row_flag_counts(self):
        row = {"class_name": "NumericJudge", "backend": "rhesis", "ground_truth_required": True}

        assert not applies(row, Expectations())
