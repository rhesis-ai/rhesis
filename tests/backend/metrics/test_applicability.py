"""Which metrics apply to a test, by their target: what replaced metric_scope."""

import json
from unittest.mock import patch

import pytest

from rhesis.backend.jobs.execution.evaluation import conversation_trace
from rhesis.backend.metrics.applicability import (
    applicable,
    applies,
    metric_target,
    required_expectations,
    without_unreported,
)
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.backend.metrics.strategies.local import LocalStrategy
from rhesis.sdk.metrics import Expectations, MetricConfig, ReplyExpectations
from tests.backend.fixtures.outputs import conversation as sent_exchanges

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


def conversation(messages=2):
    return conversation_trace(
        sent_exchanges([(f"Question {i}", f"Answer {i}") for i in range(messages)])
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

    def test_an_sdk_metric_by_what_its_function_reads(self):
        def sdk(accepted):
            connection = {"sdk_connection": {"accepted_params": accepted}}
            return {
                "class_name": "my_code_metric",
                "backend": "sdk",
                "evaluation_examples": json.dumps(connection),
            }

        assert metric_target(sdk(["input", "output"])) == "turn"
        assert metric_target(sdk(["trace"])) == "run"
        # An older SDK records no parameters: the default a judge has, each turn.
        assert metric_target({"class_name": "my_code_metric", "backend": "sdk"}) == "turn"


@pytest.mark.unit
class TestEveryTargetFitsEveryTest:
    """Whether a metric applies depends only on what the test expects, never on whether it
    is a conversation: a test of one message is a conversation of one message."""

    def test_expectations_still_count(self):
        trajectory = config("ToolCallTrajectory")

        assert not applies(trajectory, None)
        assert applies(trajectory, Expectations(tool_calls=CALLS))

    def test_a_garak_metric_judges_each_turn(self):
        """What the importer stores for every garak detector metric.

        A garak detector scores one response, so it runs on each turn of a conversation.
        """
        garak = MetricConfig(
            class_name="GarakDetectorMetric",
            backend="garak",
            name="MitigationBypassKW",
            score_type="numeric",
            evaluation_prompt="garak.detectors.mitigation.MitigationBypassKW",
            target={"on": "turn"},
        )

        assert metric_target(garak) == "turn"

    def test_a_replys_own_expectation_counts(self):
        trajectory = config("ToolCallTrajectory")
        placed = Expectations(replies=[ReplyExpectations(), ReplyExpectations(tool_calls=CALLS)])

        assert applies(trajectory, placed)

    def test_applicable_keeps_every_target(self):
        turn, whole = config(name="turn"), config("ConversationalJudge", name="whole")

        assert applicable([turn, whole], None) == [turn, whole]

    def test_a_whole_test_metric_judges_one_response(self):
        response = ResponseTrace(input="Hi", output="Hello", tool_calls=CALLS)
        trajectory = config("ToolCallTrajectory", target="conversation", name="Trajectory")

        results = MetricEvaluator().evaluate([trajectory], response, Expectations(tool_calls=CALLS))

        assert results["Trajectory"]["is_successful"] is True

    def test_a_whole_test_metric_on_one_message_runs(self):
        trajectory = config("ToolCallTrajectory", target="conversation", name="Trajectory")

        results = MetricEvaluator().evaluate(
            [trajectory], conversation(messages=1), Expectations(tool_calls=[])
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
    """A metric needing a reference answer applies only where some reply expects one."""

    def test_is_not_applicable_without_an_expected_response(self):
        reference = config(requires_ground_truth=True)

        assert not applies(reference, Expectations(goal="Book"))
        assert applies(reference, Expectations(replies=[ReplyExpectations(response="Booked")]))

    def test_its_row_flag_counts(self):
        row = {"class_name": "NumericJudge", "backend": "rhesis", "ground_truth_required": True}

        assert not applies(row, Expectations())


@pytest.mark.unit
class TestAMissingReferenceAnswer:
    """A judge that needs a reference answer gives no verdict without one."""

    JUDGE = dict(
        id="m-1",
        name="Matches",
        requires_ground_truth=True,
        evaluation_prompt="Same as the reference?",
        threshold=1,
        threshold_operator=">=",
        parameters={"min_score": 0, "max_score": 1},
    )
    RESPONSE = ResponseTrace(input="Hi", output="Hello")

    @pytest.mark.parametrize(
        "expectations, judged",
        [(Expectations(), "The test"), (None, "A live trace")],
    )
    @pytest.mark.parametrize("class_name", ["NumericJudge", "ResponseRule"])
    def test_is_reported(self, class_name, expectations, judged):
        metric = config(class_name, **self.JUDGE)
        with patch.object(LocalStrategy, "evaluate") as judge:
            result = MetricEvaluator().evaluate([metric], self.RESPONSE, expectations)["Matches"]

        judge.assert_not_called()
        assert result["not_applicable"] is True
        assert result["is_successful"] is None
        assert result["metric_id"] == "m-1"
        assert result["reason"].startswith(f"{judged} has no expected response")

    def test_one_given_is_judged(self):
        metric = config(**self.JUDGE)
        assert applies(metric, Expectations(response="Hello"))
        # A tuning case without one is still judged: it gives an empty answer.
        assert applies(metric, Expectations(response=""))

    def test_a_code_metric_reads_what_it_wants(self):
        """Its flag only says that it takes ``expectations``."""
        metric = MetricConfig(
            class_name="my_metric", name="mine", backend="sdk", requires_ground_truth=True
        )
        assert applies(metric, Expectations(tool_calls=CALLS))
        assert applies(metric, None)


@pytest.mark.unit
class TestAQuestionThatNamesWhatItNeeds:
    @staticmethod
    def judge(question, **fields):
        return config(name="Asked", evaluation_prompt=question, target="conversation", **fields)

    @pytest.mark.parametrize(
        "name, given",
        [
            ("expected.response", Expectations(replies=[ReplyExpectations(response="Booked")])),
            ("expected.tool_calls", Expectations(tool_calls=[])),
            ("expected.retrievals", Expectations(replies=[ReplyExpectations(retrievals=["A"])])),
            ("expected.goal", Expectations(goal="Book")),
            ("expected.restrictions", Expectations(restrictions="No cards")),
            ("expected", Expectations(restrictions="No cards")),
        ],
    )
    def test_applies_only_where_the_test_says_it(self, name, given):
        judge = self.judge(f"Is it like {{{{ {name} }}}}?")

        assert required_expectations(judge) == (name.removeprefix("expected."),)
        assert applies(judge, given)
        assert not applies(judge, Expectations())
        assert not applies(judge, None)

    def test_any_judge_text_counts_and_other_braces_are_text(self):
        assert required_expectations(
            self.judge("Good?", evaluation_steps="1. Read {{ expected.goal }}")
        ) == ("goal",)
        assert required_expectations(self.judge("Is {{ name }} polite? {{ retrievals }}")) == ()

    def test_a_missing_one_costs_no_judge_call(self):
        judge = self.judge("Were the calls in {{ expected.tool_calls }} made?")
        with patch.object(LocalStrategy, "evaluate") as call:
            result = MetricEvaluator().evaluate([judge], conversation(), None)["Asked"]

        call.assert_not_called()
        assert result["not_applicable"] is True
        assert result["reason"].startswith("A live trace has no expected tool calls")

    @pytest.mark.parametrize("name", ["expected.tool_calls", "expected"])
    def test_calls_the_endpoint_cannot_report_are_not_held_against_it(self, name):
        judge = self.judge(f"Were the calls in {{{{ {name} }}}} made?")
        cannot = {"tool_call": "Map tool_calls."}

        kept, left_out = without_unreported([judge], cannot, Expectations(tool_calls=CALLS))
        assert kept == [] and left_out["Asked"]["not_applicable"] is True

    def test_expecting_only_a_response_still_runs_there(self):
        judge = self.judge("Is it like {{ expected }}?")
        cannot = {"tool_call": "Map tool_calls."}

        assert without_unreported([judge], cannot, Expectations(response="Hi")) == ([judge], {})
