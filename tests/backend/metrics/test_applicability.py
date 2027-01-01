"""Which metrics apply to a test, by their target: what replaced metric_scope."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.evaluation import conversation_trace
from rhesis.backend.metrics.applicability import (
    applicable,
    applies,
    fits,
    metric_target,
    without_unreported,
)
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.backend.metrics.strategies.local import LocalStrategy
from rhesis.sdk.metrics import Expectations, MetricConfig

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
class TestFits:
    def test_a_conversation_target_needs_a_conversation(self):
        assert not fits(config("ConversationalJudge"), conversation=False)
        assert fits(config("ConversationalJudge"), conversation=True)

    @pytest.mark.parametrize("target", [None, "turn", "run", "tool_call"])
    def test_other_targets_judge_both(self, target):
        assert fits(config(target=target), conversation=False)
        assert fits(config(target=target), conversation=True)

    def test_a_conversation_has_no_reference_answer(self):
        reference = config(requires_ground_truth=True)

        assert fits(reference, conversation=False)
        assert not fits(reference, conversation=True)
        assert not fits(SimpleNamespace(class_name="X", requires_ground_truth=True), True)

    def test_a_class_needing_a_reference_answer_counts_whatever_its_row_says(self):
        """DeepEval's contextual recall compares with one; its seeded row says it doesn't."""
        row = {
            "backend": "deepeval",
            "class_name": "DeepEvalContextualRecall",
            "ground_truth_required": False,
        }

        assert fits(row, conversation=False)
        assert not fits(row, conversation=True)

    def test_a_mock_is_no_reference_metric(self):
        assert fits(MagicMock(), conversation=True)

    def test_expectations_still_count(self):
        trajectory = config("ToolCallTrajectory")

        assert not applies(trajectory, None, conversation=True)
        assert applies(trajectory, Expectations(tool_calls=CALLS), conversation=True)

    def test_a_garak_metric_judges_a_turn_of_either(self):
        """What the importer stores for every garak detector metric.

        A garak detector scores one response, so it runs per turn on a conversation
        too. Its probe notes only exist on garak's own single-turn tests, and the
        detectors that need them report no verdict without them rather than a hit.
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
        assert fits(garak, conversation=False)
        assert fits(garak, conversation=True)

    def test_applicable_keeps_what_fits(self):
        turn, whole = config(name="turn"), config("ConversationalJudge", name="whole")

        assert applicable([turn, whole], None) == [turn]
        assert applicable([turn, whole], None, conversation=True) == [turn, whole]


@pytest.mark.unit
class TestTheEvaluatorLeavesOut:
    def _trajectory(self, target):
        return config("ToolCallTrajectory", target=target, name="Trajectory")

    def test_a_conversation_metric_on_one_response(self):
        response = ResponseTrace(input="Hi", output="Hello", tool_calls=CALLS)

        results = MetricEvaluator().evaluate(
            [self._trajectory("conversation")], response, Expectations(tool_calls=CALLS)
        )

        assert results == {}

    def test_not_on_a_conversation(self):
        results = MetricEvaluator().evaluate(
            [self._trajectory("conversation")], conversation(), Expectations(tool_calls=[])
        )

        assert results["Trajectory"]["is_successful"] is True

    def test_a_one_turn_conversation_is_still_one(self):
        results = MetricEvaluator().evaluate(
            [self._trajectory("conversation")], conversation(turns=1), Expectations(tool_calls=[])
        )

        assert "Trajectory" in results

    def test_unless_told_it_is_one(self):
        response = ResponseTrace(input="Hi", output="Hello")

        results = MetricEvaluator().evaluate(
            [self._trajectory("conversation")],
            response,
            Expectations(tool_calls=[]),
            conversation=True,
        )

        assert "Trajectory" in results


@pytest.mark.unit
class TestAMissingReferenceAnswer:
    """A judge that needs an expected response gives no verdict without one."""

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
class TestANamedValue:
    """A judge naming ``{{ expected.x }}`` is applicable where the test has it."""

    @pytest.mark.parametrize(
        "name, expectations, conversation",
        [
            ("response", Expectations(response="Paris"), False),
            ("tool_calls", Expectations(tool_calls=CALLS), False),
            ("tool_calls", Expectations(tool_calls_per_turn=[CALLS, None]), True),
            ("goal", Expectations(goal="A refund"), True),
            ("restrictions", Expectations(restrictions="No advice"), True),
        ],
    )
    def test_applies_where_the_test_has_it(self, name, expectations, conversation):
        metric = config(evaluation_prompt=f"Compare with {{{{ expected.{name} }}}}")

        assert applies(metric, expectations, conversation)
        assert not applies(metric, Expectations(), conversation)

    def test_any_text_of_the_judge_can_name_it(self):
        metric = config(evaluation_prompt="Judge it", evaluation_steps="{{ expected.goal }}")
        assert not applies(metric, Expectations(), conversation=True)

    def test_a_conversation_has_no_expected_response(self):
        metric = config(evaluation_prompt="{{ expected.response }}")
        assert not fits(metric, conversation=True)

    def test_other_classes_keep_their_braces_as_text(self):
        metric = config("ToolCallTrajectory", evaluation_prompt="{{ expected.response }}")
        assert applies(metric, Expectations(tool_calls=CALLS))

    def test_the_result_says_what_is_missing(self):
        metric = config(name="Goal met", evaluation_prompt="{{ expected.goal }}")
        results = MetricEvaluator(model=MagicMock()).evaluate(
            [metric], ResponseTrace(input="Hi", output="Hello"), Expectations(response="Hello")
        )
        assert results["Goal met"]["not_applicable"] is True
        assert "no expected goal" in results["Goal met"]["reason"]

    def test_calls_the_endpoint_cannot_report_are_not_compared(self):
        metric = config(evaluation_prompt="{{ expected.tool_calls }}")
        kept, skipped = without_unreported([metric], {"tool_call": "Map tool_calls."})

        assert kept == []
        assert "can't report" in next(iter(skipped.values()))["reason"]

    def test_tool_use_is_not_judged_when_the_endpoint_cannot_report_calls(self):
        metric = MetricConfig(name="Tool use", class_name="DeepEvalToolUse", backend="deepeval")
        assert without_unreported([metric], {"tool_call": "Map tool_calls."})[0] == []
        assert without_unreported([metric], {"retrieval": "Map context."})[0] == [metric]
