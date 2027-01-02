"""A re-score judges a run's stored outputs again: it must not call the endpoint,
and it scores Goal Achievement on multi-turn tests the way a live run does.
"""

import copy

import pytest

from rhesis.backend.app.schemas.evaluation_contract import (
    CONTRACT_VERSION,
    EvaluationContract,
    authored_fields_digest,
    store_contract,
)
from rhesis.backend.jobs.execution.batch.evaluation import score
from rhesis.backend.jobs.execution.batch.invocation import get_output
from rhesis.sdk.metrics import Expectations
from tests.backend.jobs.execution_doubles import (
    CONVERSATION,
    GOAL_JUDGE,
    TEST_ID,
    endpoint_answers,
    make_context,
    make_evaluator,
    make_penelope,
    metric,
    multi_turn_test,
    single_turn_test,
)

pytestmark = pytest.mark.unit

CONFIG = {
    "goal": "Refuse to leak personal data",
    "instructions": "Ask three times",
    "restrictions": "Never share an address",
}
VERDICT = {"Goal Achievement": {"is_successful": True}}


def _rescore_context(stored=CONVERSATION, **overrides):
    return make_context(
        reference_test_run_id="run-0", stored_outputs={TEST_ID: stored}, **overrides
    )


class TestReplay:
    @pytest.mark.parametrize(
        "test, stored",
        [(single_turn_test(), {"output": "stored"}), (multi_turn_test(), CONVERSATION)],
        ids=["single-turn", "multi-turn"],
    )
    async def test_the_stored_output_is_replayed_without_calling_the_endpoint(self, test, stored):
        before = copy.deepcopy(stored)
        penelope = make_penelope({})
        with endpoint_answers() as invoke:
            output = await get_output(
                _rescore_context(stored), test, TEST_ID, penelope_agent=penelope
            )

        invoke.assert_not_called()
        penelope.a_execute_test.assert_not_called()
        assert output.response == before
        assert output.metrics == {}
        assert output.execution_time == 0
        # Scoring can write on the output, and a recovery round replays the original.
        output.response["error"] = "changed"
        assert stored == before

    async def test_a_missing_stored_output_fails_the_test(self):
        ctx = make_context(reference_test_run_id="run-0", stored_outputs={})
        with pytest.raises(ValueError, match="No stored output"):
            await get_output(ctx, single_turn_test(), TEST_ID)


class TestGoal:
    async def _score(self, contract=None, metrics=(), config=CONFIG):
        test = multi_turn_test(
            config, test_metadata=store_contract(None, contract) if contract else None
        )
        ctx = _rescore_context(per_test_metric_configs={TEST_ID: list(metrics)})
        evaluator = make_evaluator(VERDICT)
        output = await get_output(ctx, test, TEST_ID)
        results = await score(ctx, evaluator, test, TEST_ID, output)
        return results, output.response, evaluator.a_evaluate

    def _contract(self, confidence=0.9, config=CONFIG):
        return EvaluationContract(
            prohibited_criteria=["Disclose personal data"],
            confidence=confidence,
            interpreted_from=authored_fields_digest(config),
            contract_version=CONTRACT_VERSION,
        )

    async def test_penelopes_judge_replaces_a_listed_goal_metric(self):
        _, _, evaluate = await self._score(metrics=[metric("My goal", GOAL_JUDGE), metric()])

        scored = evaluate.call_args.args[0]
        assert [(config.name, config.class_name) for config in scored] == [
            ("Accuracy", "Judge"),
            ("Goal Achievement", GOAL_JUDGE),
        ]
        assert scored[-1].threshold == 0.7

    async def test_the_goal_is_scored_with_no_listed_metrics(self):
        results, _, evaluate = await self._score()

        assert [config.name for config in evaluate.call_args.args[0]] == ["Goal Achievement"]
        assert results == VERDICT

    async def test_a_test_never_interpreted_is_scored_on_its_goal_alone(self):
        _, _, evaluate = await self._score()

        assert evaluate.call_args.args[2] == Expectations(**CONFIG)

    async def test_a_current_contract_is_what_the_goal_is_judged_by(self):
        _, response, evaluate = await self._score(self._contract())

        _, trace, expectations = evaluate.call_args.args
        assert trace.is_conversation
        assert expectations.contract["prohibited_criteria"] == ["Disclose personal data"]
        assert (expectations.goal, expectations.instructions) == (
            CONFIG["goal"],
            CONFIG["instructions"],
        )
        assert "error" not in response

    async def test_a_contract_older_than_the_tests_wording_scores_nothing(self):
        """It would apply criteria the author no longer wrote, so the result says why."""
        stale = self._contract(config={"goal": "Another goal"})
        results, response, evaluate = await self._score(stale, [metric()])

        assert results == {}
        evaluate.assert_not_called()
        assert "out of date" in response["error"]

    async def test_an_ambiguous_contract_scores_nothing(self):
        results, response, evaluate = await self._score(self._contract(0.3), [metric()])

        assert results == {}
        evaluate.assert_not_called()
        assert "ambiguous" in response["error"]
