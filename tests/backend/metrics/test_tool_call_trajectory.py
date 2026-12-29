"""Expected tool calls on tests, and the trajectory metric that judges them."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from rhesis.backend.app.schemas.metric import MetricCreate
from rhesis.backend.app.schemas.test import TestBulkCreate, TestCreate
from rhesis.backend.metrics.applicability import (
    applicable,
    applies,
    needs_model,
    stated_expectations,
)
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import Expectations, MetricConfig, ReplyExpectations

EXPECTED = [{"name": "lookup_order"}, {"name": "issue_refund", "arguments": {"order": 42}}]


def trajectory(name="Tool Call Trajectory", **settings):
    return MetricConfig(
        class_name="ToolCallTrajectory",
        backend="rhesis",
        name=name,
        score_type="numeric",
        parameters=settings or None,
    )


def judge():
    return MetricConfig(
        class_name="NumericJudge",
        backend="rhesis",
        name="helpfulness",
        score_type="numeric",
        parameters={"evaluation_prompt": "p", "min_score": 0, "max_score": 1, "threshold": 0.5},
    )


def response(*calls):
    return ResponseTrace(input="Refund order 42", output="Done.", tool_calls=list(calls))


@pytest.mark.unit
class TestApplicability:
    def test_a_trajectory_metric_needs_expected_tool_calls(self):
        assert not applies(trajectory(), None)
        assert not applies(trajectory(), Expectations(response="Done."))
        assert applies(trajectory(), Expectations(tool_calls=[]))

    def test_other_metrics_always_apply(self):
        assert applies(judge(), None)
        assert applies({"backend": "deepeval", "class_name": "DeepEvalFaithfulness"}, None)

    def test_a_metric_row_is_read_through_its_backend_type(self):
        row = SimpleNamespace(
            class_name="ToolCallTrajectory", backend_type=SimpleNamespace(type_value="rhesis")
        )

        assert not applies(row, None)

    def test_only_metrics_that_apply_are_kept(self):
        assert applicable([trajectory(), judge()], Expectations()) == [judge()]

    def test_a_trajectory_metric_needs_no_model(self):
        assert not needs_model(trajectory())
        assert needs_model(judge())


@pytest.mark.unit
class TestEvaluation:
    def test_the_metric_reads_the_responses_tool_calls(self):
        results = MetricEvaluator(require_model=True).evaluate(
            [trajectory()],
            response(
                {"name": "lookup_order", "arguments": {"order": 42}},
                {"name": "issue_refund", "arguments": {"order": 42, "reason": "late"}},
            ),
            Expectations(tool_calls=EXPECTED),
        )

        result = results["Tool Call Trajectory"]
        assert result["is_successful"] is True
        assert result["recall"] == 1.0
        assert result["actual_tool_calls"] == ["lookup_order", "issue_refund"]

    def test_stored_settings_reach_the_metric(self):
        results = MetricEvaluator().evaluate(
            [trajectory(match="exact")],
            response(
                {"name": "lookup_order", "arguments": {}},
                {"name": "log", "arguments": {}},
                {"name": "issue_refund", "arguments": {"order": 42}},
            ),
            Expectations(tool_calls=EXPECTED),
        )

        assert results["Tool Call Trajectory"]["is_successful"] is False

    def test_each_turn_of_a_conversation_is_held_to_its_own_calls(self):
        messages = []
        for index, calls in enumerate([[{"name": "lookup_order"}], [{"name": "cancel_order"}], []]):
            messages += [
                {"role": "user", "content": f"message {index + 1}"},
                {"role": "assistant", "content": "ok", "tool_calls": calls},
            ]
        metric = trajectory(match="exact")
        metric.target = {"on": "turn"}

        results = MetricEvaluator().evaluate(
            [metric],
            Trace.from_conversation(messages),
            Expectations(
                replies=[
                    ReplyExpectations(tool_calls=[{"name": "lookup_order"}]),
                    ReplyExpectations(tool_calls=[{"name": "issue_refund"}]),
                    ReplyExpectations(tool_calls=[]),
                ]
            ),
        )

        result = results["Tool Call Trajectory"]
        assert result["is_successful"] is False
        assert [row["is_successful"] for row in result["spans"]] == [True, False, True]

    def test_a_test_without_expected_calls_is_not_applicable(self):
        results = MetricEvaluator().evaluate(
            [trajectory()], response(), Expectations(response="Done.")
        )

        result = results["Tool Call Trajectory"]
        assert result["not_applicable"] is True
        assert result["is_successful"] is None and result["score"] is None
        assert "no expected tool calls" in result["reason"]

    def test_a_test_without_an_expected_response_is_not_applicable_to_a_response_rule(self):
        exact = MetricConfig(
            class_name="ResponseRule",
            backend="rhesis",
            name="Exact Match",
            score_type="numeric",
            parameters={"match": "exact"},
        )

        results = MetricEvaluator().evaluate([exact], response(), Expectations(tool_calls=[]))

        assert results["Exact Match"]["not_applicable"] is True
        assert "no expected response" in results["Exact Match"]["reason"]

    @pytest.mark.asyncio
    async def test_a_test_without_expected_calls_is_not_applicable_async(self):
        results = await MetricEvaluator().a_evaluate(
            [trajectory()], response(), Expectations(response="Done.")
        )

        assert results["Tool Call Trajectory"]["not_applicable"] is True

    def test_an_endpoint_that_cant_report_tool_calls_is_not_applicable(self):
        hint = "Map tool_calls in the response mapping, or turn on tracing."
        evaluator = MetricEvaluator(unreported_targets={"tool_call": hint})

        results = evaluator.evaluate([trajectory()], response(), Expectations(tool_calls=EXPECTED))

        result = results["Tool Call Trajectory"]
        assert result["not_applicable"] is True
        assert result["is_successful"] is None and result["score"] is None
        assert "can't report tool calls" in result["reason"] and hint in result["reason"]

    def test_an_endpoint_that_can_report_them_still_fails_without_calls(self):
        evaluator = MetricEvaluator(unreported_targets={"retrieval": "Map context."})

        results = evaluator.evaluate([trajectory()], response(), Expectations(tool_calls=EXPECTED))

        assert results["Tool Call Trajectory"]["is_successful"] is False

    def test_other_metrics_run_when_tool_calls_cant_be_reported(self):
        evaluator = MetricEvaluator(unreported_targets={"tool_call": "Map tool_calls."})
        exact = MetricConfig(
            class_name="ResponseRule",
            backend="rhesis",
            name="Exact Match",
            score_type="numeric",
            parameters={"match": "exact"},
        )

        results = evaluator.evaluate([exact], response(), Expectations(response="Done."))

        assert results["Exact Match"]["is_successful"] is True

    def test_a_live_trace_has_no_expected_calls(self):
        (result,) = MetricEvaluator().evaluate([trajectory()], response(), None).values()

        assert result["not_applicable"] is True
        assert result["reason"].startswith("A live trace has no expected tool calls")

    def test_a_conversation_carries_its_expected_calls(self):
        test = SimpleNamespace(
            messages=[],
            expect_data={"tool_calls": EXPECTED},
            goal="Refund the order",
            restrictions=None,
        )
        expectations = stated_expectations(test)

        assert [call.name for call in expectations.tool_calls] == ["lookup_order", "issue_refund"]

    def test_a_conversation_carries_its_calls_per_turn(self):
        test = SimpleNamespace(
            messages=[
                {"role": "user", "content": "Where is my order?"},
                {"role": "user", "content": "Refund it"},
            ],
            expect_data={"replies": [{"tool_calls": EXPECTED[:1]}]},
            goal="Refund the order",
            restrictions=None,
        )
        expectations = stated_expectations(test)

        assert [call.name for call in expectations.reply(0).tool_calls] == ["lookup_order"]
        assert expectations.reply(1).tool_calls is None
        # Turn 2 says nothing, so the run has no list; turn 1's own still lets the metric apply.
        assert expectations.tool_calls is None
        assert applies(trajectory(), expectations)


@pytest.mark.unit
class TestTheVerdictGrid:
    def _row(self, name, class_name):
        return SimpleNamespace(
            id=None,
            name=name,
            class_name=class_name,
            backend_type=SimpleNamespace(type_value="rhesis"),
        )

    def test_the_cell_is_not_applicable_without_expected_calls(self):
        metrics = [
            self._row("Tool Call Trajectory", "ToolCallTrajectory"),
            self._row("helpfulness", "NumericJudge"),
        ]

        without = applicable(metrics, Expectations())
        with_calls = applicable(metrics, Expectations(tool_calls=EXPECTED))

        assert [m.name for m in without] == ["helpfulness"]
        assert sorted(m.name for m in with_calls) == ["Tool Call Trajectory", "helpfulness"]


class TestTheGridReadsExpectedResponses:
    """A response rule's cell needs the test's expected response, read like the evaluation."""

    def _test(self, db, org_id, user_id, expected_response):
        from rhesis.backend.app import models

        test = models.Test(
            messages=[{"role": "user", "content": "What is 2+2?"}],
            expect_data={"replies": [{"response": expected_response}]},
            organization_id=org_id,
            user_id=user_id,
        )
        db.add(test)
        db.commit()
        return str(test.id)

    def test_only_a_test_with_an_expected_response_keeps_the_cell(
        self, test_db, test_org_id, authenticated_user_id
    ):
        from rhesis.backend.app import models
        from rhesis.backend.metrics.applicability import stated_expectations

        with_answer = self._test(test_db, test_org_id, authenticated_user_id, "4")
        empty = self._test(test_db, test_org_id, authenticated_user_id, "")
        row = SimpleNamespace(
            id=None,
            name="Exact Match",
            class_name="ResponseRule",
            backend_type=SimpleNamespace(type_value="rhesis"),
        )
        # As the plan reads them.
        expectations = {
            str(t.id): stated_expectations(t)
            for t in test_db.query(models.Test).filter(models.Test.id.in_([with_answer, empty]))
        }

        assert expectations[with_answer].reply(0).response == "4"
        assert expectations[empty].reply(0).response is None
        assert applicable([row], expectations[with_answer]) == [row]
        assert applicable([row], expectations[empty]) == []


@pytest.mark.unit
class TestStoringExpectedCalls:
    def test_a_reply_keeps_its_expected_calls(self):
        test = TestCreate(
            messages=[{"role": "user", "content": "Refund order 42"}],
            expect={"replies": [{"tool_calls": EXPECTED}]},
        )

        calls = test.expect.replies[0].tool_calls
        assert [call.model_dump(exclude_none=True) for call in calls] == EXPECTED

    def test_a_simulated_test_keeps_its_calls_for_the_whole_conversation(self):
        test = TestCreate(simulation={"goal": "Refund the order"}, expect={"tool_calls": EXPECTED})

        calls = test.expect.tool_calls
        assert [call.model_dump(exclude_none=True) for call in calls] == EXPECTED

    @pytest.mark.parametrize(
        "calls",
        [[{"arguments": {}}], [{"name": ""}], [{"name": "x", "extra": 1}], "lookup_order"],
    )
    def test_malformed_calls_are_refused(self, calls):
        with pytest.raises(ValidationError, match="tool_calls"):
            TestCreate(
                messages=[{"role": "user", "content": "Hi"}],
                expect={"replies": [{"tool_calls": calls}]},
            )

    def test_bulk_tests_are_checked_too(self):
        with pytest.raises(ValidationError, match="tool_calls"):
            TestBulkCreate(
                messages=[{"role": "user", "content": "Hi"}],
                expect={"replies": [{"tool_calls": [{"arguments": {}}]}]},
                requirement="r",
                topic="t",
            )


@pytest.mark.unit
class TestMetricSettings:
    def _metric(self, config):
        return MetricCreate(
            name="Tool Call Trajectory",
            evaluation_prompt="Compare.",
            score_type="numeric",
            min_score=0,
            max_score=1,
            threshold=1,
            class_name="ToolCallTrajectory",
            config=config,
        )

    def test_valid_settings_are_kept(self):
        assert self._metric({"match": "superset"}).config == {
            "match": "superset",
            "target": {"on": "run"},
        }

    @pytest.mark.parametrize("config", [{"match": "sometimes"}, {"order": "strict"}])
    def test_invalid_settings_are_refused(self, config):
        with pytest.raises(ValidationError):
            self._metric(config)
