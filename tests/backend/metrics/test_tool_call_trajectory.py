"""Expected tool calls on tests, and the trajectory metric that judges them."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from rhesis.backend.app.schemas.metric import MetricCreate
from rhesis.backend.app.schemas.test import TestCreate
from rhesis.backend.app.schemas.test_set import TestData
from rhesis.backend.jobs.execution.evaluation import conversation_expectations
from rhesis.backend.jobs.execution.metric_plan import _cell_keys_for_test
from rhesis.backend.metrics.applicability import applicable, applies, needs_model
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import Expectations, MetricConfig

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
                tool_calls_per_turn=[[{"name": "lookup_order"}], [{"name": "issue_refund"}], []]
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

    def test_a_live_trace_that_holds_tool_calls_is_judged_whatever_the_settings_say(self):
        """The app's own calls send spans even when tracing is off for the calls Rhesis makes."""
        evaluator = MetricEvaluator(unreported_targets={"tool_call": "Turn on tracing."})
        expected = Expectations(tool_calls=EXPECTED)

        for calls, skipped in ((EXPECTED, False), ([], True)):
            trace = Trace.from_response("Refund order 42", "Done.", tool_calls=calls)
            result = evaluator.evaluate([trajectory()], trace, expected)["Tool Call Trajectory"]
            assert bool(result.get("not_applicable")) is skipped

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
        expectations = conversation_expectations(
            {"goal": "Refund the order", "expected_tool_calls": EXPECTED}
        )

        assert [call.name for call in expectations.tool_calls] == ["lookup_order", "issue_refund"]

    def test_a_conversation_carries_its_calls_per_turn(self):
        expectations = conversation_expectations(
            {"goal": "Refund the order", "expected_tool_calls_per_turn": [EXPECTED[:1], None]}
        )

        assert [call.name for call in expectations.turn_tool_calls(0)] == ["lookup_order"]
        assert expectations.turn_tool_calls(1) is None
        # The whole conversation is held to its turns' calls, so the metric applies.
        assert applies(trajectory(), expectations, conversation=True)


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
        keyed = [
            (
                "Tool Call Trajectory",
                self._row("Tool Call Trajectory", "ToolCallTrajectory"),
                False,
            ),
            ("helpfulness", self._row("helpfulness", "NumericJudge"), False),
        ]

        without = _cell_keys_for_test(keyed, False, "t1", Expectations())
        with_calls = _cell_keys_for_test(keyed, False, "t2", Expectations(tool_calls=EXPECTED))

        assert list(without.values()) == ["helpfulness"]
        assert sorted(with_calls.values()) == ["Tool Call Trajectory", "helpfulness"]


class TestTheGridReadsExpectedResponses:
    """A response rule's cell needs the test's expected response, read like the evaluation."""

    def _test(self, db, org_id, user_id, expected_response):
        from rhesis.backend.app import models

        prompt = models.Prompt(
            content="What is 2+2?",
            expected_response=expected_response,
            language_code="en",
            organization_id=org_id,
            user_id=user_id,
        )
        db.add(prompt)
        db.flush()
        test = models.Test(prompt_id=prompt.id, organization_id=org_id, user_id=user_id)
        db.add(test)
        db.commit()
        return str(test.id)

    def test_only_a_test_with_an_expected_response_keeps_the_cell(
        self, test_db, test_org_id, authenticated_user_id
    ):
        from rhesis.backend.jobs.execution.metric_plan import _expectations_by_test

        with_answer = self._test(test_db, test_org_id, authenticated_user_id, "4")
        empty = self._test(test_db, test_org_id, authenticated_user_id, "")
        row = SimpleNamespace(
            id=None,
            name="Exact Match",
            class_name="ResponseRule",
            backend_type=SimpleNamespace(type_value="rhesis"),
        )
        keyed = [("Exact Match", row, False)]

        expectations = _expectations_by_test(test_db, keyed, [with_answer, empty])

        assert expectations[with_answer].response == "4"
        assert expectations[empty].response is None
        kept = _cell_keys_for_test(keyed, False, with_answer, expectations[with_answer])
        assert list(kept.values()) == ["Exact Match"]
        assert _cell_keys_for_test(keyed, False, empty, expectations[empty]) == {}


@pytest.mark.unit
class TestStoringExpectedCalls:
    def test_a_single_turn_test_keeps_its_expected_calls(self):
        test = TestCreate(
            prompt={"content": "Refund order 42"},
            test_configuration={"expected_tool_calls": EXPECTED},
        )

        assert test.test_configuration["expected_tool_calls"] == EXPECTED

    def test_a_multi_turn_test_keeps_its_expected_calls(self):
        test = TestCreate(
            test_configuration={"goal": "Refund the order", "expected_tool_calls": EXPECTED}
        )

        assert test.test_configuration["expected_tool_calls"] == EXPECTED

    def test_a_multi_turn_test_keeps_its_calls_per_turn(self):
        per_turn = [EXPECTED[:1], None, []]
        test = TestCreate(
            test_configuration={
                "goal": "Refund the order",
                "expected_tool_calls_per_turn": per_turn,
            }
        )

        assert test.test_configuration["expected_tool_calls_per_turn"] == per_turn

    def test_malformed_calls_per_turn_are_refused(self):
        with pytest.raises(ValidationError, match=r"expected_tool_calls_per_turn -> 1 -> 0"):
            TestCreate(
                test_configuration={
                    "goal": "Refund the order",
                    "expected_tool_calls_per_turn": [EXPECTED, [{"arguments": {}}]],
                }
            )

    def test_a_single_turn_test_cant_have_calls_per_turn(self):
        with pytest.raises(ValidationError, match="is for multi-turn tests"):
            TestCreate(
                prompt={"content": "Refund order 42"},
                test_configuration={"expected_tool_calls_per_turn": [EXPECTED]},
            )

    @pytest.mark.parametrize(
        "calls",
        [[{"arguments": {}}], [{"name": ""}], [{"name": "x", "extra": 1}], "lookup_order"],
    )
    def test_malformed_calls_are_refused(self, calls):
        with pytest.raises(ValidationError, match="expected_tool_calls"):
            TestCreate(test_configuration={"expected_tool_calls": calls})

    def test_the_error_names_the_call_that_is_wrong(self):
        with pytest.raises(ValidationError, match=r"expected_tool_calls: 1 -> name"):
            TestCreate(
                test_configuration={"expected_tool_calls": [{"name": "a"}, {"arguments": {}}]}
            )

    def test_bulk_single_turn_tests_are_checked_too(self):
        with pytest.raises(ValidationError, match="expected_tool_calls"):
            TestData(
                prompt={"content": "Hi"},
                requirement="r",
                category="c",
                topic="t",
                test_configuration={"expected_tool_calls": [{"arguments": {}}]},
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
