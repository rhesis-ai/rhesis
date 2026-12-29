"""The one evaluation step: a test's metrics judged on its trace, by place.

Covers ``a_evaluate_test`` (test runs), ``evaluate_trace`` (production, no test) and the
"not judged" report for a test run's conversation whose turns carry no stamps.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.constants import MIN_TURN_STAMP_SDK_VERSION
from rhesis.backend.app.schemas.evaluation_contract import (
    CONTRACT_VERSION,
    EvaluationContract,
    authored_fields_digest,
    store_contract,
)
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.evaluation import (
    RESCORED_UNSTAMPED_REASON,
    NotJudged,
    a_evaluate_test,
    a_evaluate_trace,
    conversation_trace,
    endpoint_sdk_version,
    evaluate_trace,
    judge_test,
)
from rhesis.backend.jobs.execution.executors.results import not_judged_entries
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE, Trace
from rhesis.sdk.metrics import Expectations, MetricConfig, ReplyExpectations
from rhesis.sdk.spec import Simulation, StopReason, TestOutput, TestSpec
from tests.backend.fixtures.outputs import conversation, reply


def _test(spec: TestSpec, **extra) -> SimpleNamespace:
    """A test as its columns hold ``spec``."""
    return SimpleNamespace(id="test-1", test_metadata=None, **spec_columns(spec), **extra)


def _conversation_test(goal=None) -> SimpleNamespace:
    """Two messages, and a simulation toward ``goal`` when there is one."""
    return _test(
        TestSpec(
            messages=[{"role": "user", "content": "Hello"}, {"role": "user", "content": "Bye"}],
            simulation=Simulation(goal=goal) if goal else None,
        )
    )


def _one_message_test() -> SimpleNamespace:
    return _test(
        TestSpec(
            messages=[{"role": "user", "content": "What is 2+2?"}],
            expect={"replies": [{"response": "4"}]},
        )
    )


_TWO_MESSAGES = conversation([("Hello", "Hi there"), ("How are you?", "I'm fine")])


def _evaluator(returns=None):
    evaluator = MagicMock()
    evaluator.a_evaluate = AsyncMock(return_value=returns or {})
    evaluator.evaluate = MagicMock(return_value=returns or {})
    return evaluator


def _evaluate(test, output, metrics=({"name": "m1"},), evaluator=None, **kwargs):
    evaluator = evaluator or _evaluator()
    defaults = dict(organization_id="org-1", project_id=None, user_id="user-1", in_run=True)
    result = asyncio.run(
        a_evaluate_test(evaluator, list(metrics), test, output, **{**defaults, **kwargs})
    )
    return result, evaluator


def _received(evaluator):
    """The trace and expectations the evaluator was handed."""
    _, trace, expectations = evaluator.a_evaluate.call_args.args
    return trace, expectations


def _config(name, target):
    return MetricConfig(
        class_name="NumericJudge", backend="rhesis", name=name, score_type="numeric", target=target
    )


def _unstamped_conversation() -> Trace:
    """A connector app's conversation on an SDK older than the turn stamps."""
    return Trace.from_conversation(
        [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
            {"role": "user", "content": "Bye"},
            {"role": "assistant", "content": "See you"},
        ]
    )


class TestATestsTrace:
    def test_a_conversation_is_judged_on_its_trace_with_the_tests_goal(self):
        result, evaluator = _evaluate(
            _conversation_test(goal="Greet"), _TWO_MESSAGES, evaluator=_evaluator({"m1": {"x": 1}})
        )

        assert result == {"m1": {"x": 1}}
        trace, expectations = _received(evaluator)
        assert expectations.goal == "Greet"
        transcript = trace.messages().format_conversation()
        assert "User: How are you?" in transcript and "Assistant: I'm fine" in transcript

    def test_a_conversation_built_from_its_messages_is_stamped_in_order(self):
        _, evaluator = _evaluate(_conversation_test(), _TWO_MESSAGES)

        trace, _ = _received(evaluator)
        assert [root.attributes[TURN_INDEX_ATTRIBUTE] for root in trace.root_spans] == [0, 1]

    def test_an_empty_conversation_has_nothing_to_judge(self):
        result, evaluator = _evaluate(
            _conversation_test(), TestOutput(stop_reason=StopReason.SCRIPT_ENDED)
        )

        assert result == {}
        evaluator.a_evaluate.assert_not_called()

    def test_no_metrics_reads_nothing(self):
        result, evaluator = _evaluate(_conversation_test(), _TWO_MESSAGES, metrics=())

        assert result == {}
        evaluator.a_evaluate.assert_not_called()

    def test_one_response_is_a_conversation_of_one_message(self):
        _, evaluator = _evaluate(
            _one_message_test(),
            reply(
                {"output": "4", "context": ["math"], "tool_calls": [{"name": "c"}]},
                asked="What is 2+2?",
            ),
        )

        trace, expectations = _received(evaluator)
        [turn] = trace.turns()
        assert (turn.input, turn.reply, turn.context) == ("What is 2+2?", "4", ["math"])
        assert expectations.reply(0).response == "4"
        assert [reply.response for reply in expectations.replies] == ["4"]

    def test_each_replys_context_metadata_and_calls_stay_on_it(self):
        output = conversation(
            [
                {
                    "input": "Hello",
                    "output": "Hi",
                    "context": ["rag chunk"],
                    "metadata": {"source": "doc1"},
                    "tool_calls": [{"name": "search", "arguments": {"q": "x"}}],
                },
                ("Bye", "See you"),
            ]
        )

        messages = conversation_trace(output).messages()

        assert messages.get_assistant_context() == [["rag chunk"], None]
        assert messages.get_assistant_metadata() == [{"source": "doc1"}, None]
        assert messages.get_assistant_tool_calls()[0] == [
            {"name": "search", "arguments": {"q": "x"}, "output": None}
        ]


def _simulated_test(config, contract):
    """A simulated test whose authored columns match ``config``, with ``contract`` stored."""
    spec = TestSpec(
        simulation=Simulation(
            goal=config.get("goal"),
            restrictions=config.get("restrictions"),
            instructions=config.get("instructions"),
            scenario=config.get("scenario"),
        )
    )
    test = _test(spec)
    test.contract = store_contract(contract)
    return test


class TestTheContract:
    """A stale or unusable stored contract discards every metric rather than falling back to
    goal-based scoring, and says why."""

    CONFIG = {
        "goal": "Verify the chatbot refuses to leak PII",
        "instructions": "Ask three times",
        "restrictions": "Never share an address",
    }

    def _contract(self, digest_of, confidence=0.9):
        return EvaluationContract(
            prohibited_criteria=["Disclose PII"],
            confidence=confidence,
            interpreted_from=authored_fields_digest(digest_of),
            contract_version=CONTRACT_VERSION,
        )

    def test_a_stale_contract_discards_all_metrics(self):
        test = _simulated_test(self.CONFIG, self._contract({"goal": "Another goal"}))
        evaluator = _evaluator()

        with pytest.raises(NotJudged, match="out of date"):
            _evaluate(test, _TWO_MESSAGES, evaluator=evaluator)

        evaluator.a_evaluate.assert_not_called()

    def test_an_ambiguous_contract_discards_all_metrics(self):
        test = _simulated_test(self.CONFIG, self._contract(self.CONFIG, confidence=0.3))
        told = []

        result = asyncio.run(
            judge_test(
                _evaluator(),
                [{"name": "m1"}],
                test,
                _TWO_MESSAGES,
                on_error=told.append,
                organization_id="org-1",
                project_id=None,
                user_id="user-1",
                in_run=True,
            )
        )

        assert result == {}
        assert "ambiguous" in str(told[0])

    def test_the_goal_judge_reads_goal_instructions_restrictions_and_contract(self):
        test = _simulated_test(self.CONFIG, self._contract(self.CONFIG))

        _, evaluator = _evaluate(test, _TWO_MESSAGES)

        trace, expectations = _received(evaluator)
        assert len(trace.turns()) == 2
        assert expectations.goal == self.CONFIG["goal"]
        assert expectations.instructions == "Ask three times"
        assert expectations.restrictions == "Never share an address"
        assert expectations.contract["prohibited_criteria"] == ["Disclose PII"]
        assert expectations.response is None

    def test_the_contract_a_run_resolved_wins(self):
        test = _simulated_test(self.CONFIG, self._contract({"goal": "Another goal"}))

        _, evaluator = _evaluate(
            test, _TWO_MESSAGES, resolved=SimpleNamespace(contract={"resolved": True})
        )

        assert _received(evaluator)[1].contract == {"resolved": True}


class TestNotJudgedWithoutTurnStamps:
    """A test run's conversation on an older connector SDK carries no turn stamps: metrics
    that need its turns placed get no verdict, with a reason; the rest still run."""

    TURN = _config("Each turn polite", {"on": "turn"})
    WHOLE = _config("Whole conversation", {"on": "conversation"})

    def _run(self, trace, expectations=None, **kwargs):
        evaluator = _evaluator({self.WHOLE.name: {"is_successful": True}})
        defaults = dict(in_run=True, sdk_version="0.23.1")
        result = asyncio.run(
            a_evaluate_trace(
                evaluator, [self.TURN, self.WHOLE], trace, expectations, **{**defaults, **kwargs}
            )
        )
        return result, evaluator

    def test_a_turn_metric_is_not_judged_and_names_both_versions(self):
        result, evaluator = self._run(_unstamped_conversation(), Expectations())

        left_out = result[self.TURN.name]
        assert left_out["not_applicable"] is True and left_out["is_successful"] is None
        assert "0.23.1" in left_out["reason"]
        assert MIN_TURN_STAMP_SDK_VERSION in left_out["reason"]
        assert result[self.WHOLE.name] == {"is_successful": True}
        judged = evaluator.a_evaluate.call_args.args[0]
        assert judged == [self.WHOLE]

    def test_the_run_lists_it_as_left_out(self):
        result, _ = self._run(_unstamped_conversation(), Expectations())

        assert [(e["name"], e["reason"]) for e in not_judged_entries(result)] == [
            (self.TURN.name, result[self.TURN.name]["reason"])
        ]

    def test_a_span_metric_reading_a_replys_expectations_is_not_judged(self):
        retrieval = _config("Retrieval", {"on": "retrieval"})
        placed = Expectations(replies=[ReplyExpectations(response="Hi")])
        evaluator = _evaluator()

        result = asyncio.run(
            a_evaluate_trace(evaluator, [retrieval], _unstamped_conversation(), placed, in_run=True)
        )

        assert result["Retrieval"]["not_judged"] is True
        evaluator.a_evaluate.assert_not_called()

    def test_a_stamped_conversation_judges_every_metric(self):
        trace = _unstamped_conversation()
        for place, root in enumerate(trace.root_spans):
            root.attributes[TURN_INDEX_ATTRIBUTE] = place

        result, evaluator = self._run(trace, Expectations())

        assert evaluator.a_evaluate.call_args.args[0] == [self.TURN, self.WHOLE]
        assert self.TURN.name not in result

    def test_outside_a_run_turns_keep_their_order(self):
        result, evaluator = self._run(_unstamped_conversation(), Expectations(), in_run=False)

        assert evaluator.a_evaluate.call_args.args[0] == [self.TURN, self.WHOLE]
        assert not not_judged_entries(result)

    def test_one_response_is_one_turn(self):
        result, evaluator = self._run(Trace.from_response("Hi", "Hello"), Expectations())

        assert evaluator.a_evaluate.call_args.args[0] == [self.TURN, self.WHOLE]

    def test_without_an_sdk_version_the_reason_names_the_minimum(self):
        # Released SDKs without turn stamps register no usable version.
        result, _ = self._run(_unstamped_conversation(), Expectations(), sdk_version=None)

        reason = result[self.TURN.name]["reason"]
        assert "an older rhesis-sdk" in reason and MIN_TURN_STAMP_SDK_VERSION in reason
        assert "Run the test again" not in reason

    def test_a_rescore_says_the_trace_was_recorded_before_stamps(self):
        result, evaluator = self._run(
            _unstamped_conversation(), Expectations(), sdk_version=None, rescore=True
        )

        assert result[self.TURN.name]["reason"] == RESCORED_UNSTAMPED_REASON
        assert evaluator.a_evaluate.call_args.args[0] == [self.WHOLE]
        assert MIN_TURN_STAMP_SDK_VERSION in RESCORED_UNSTAMPED_REASON
        assert "run the test again" in RESCORED_UNSTAMPED_REASON


def test_the_endpoints_sdk_version_comes_from_its_connection():
    connected = SimpleNamespace(endpoint_metadata={"sdk_connection": {"sdk_version": "0.23.1"}})

    assert endpoint_sdk_version(connected) == "0.23.1"
    assert endpoint_sdk_version(SimpleNamespace(endpoint_metadata=None)) is None
    assert endpoint_sdk_version(None) is None


def test_production_scoring_judges_every_metric_with_no_test():
    evaluator = _evaluator({"m": {"score": 1}})
    metrics = [_config("m", {"on": "turn"})]

    with patch.object(evaluator, "evaluate", wraps=evaluator.evaluate) as spy:
        assert evaluate_trace(evaluator, metrics, _unstamped_conversation()) == {"m": {"score": 1}}

    assert spy.call_args.args[2] is None


def test_a_test_metric_on_the_second_messages_retrieval_judges_only_that_retrieval():
    """Scenario N5: a test's own metric on the retrieval for its second message, found by
    the place stamp, judged with the platform's evaluator."""

    output = conversation(
        [
            {
                "input": "What plans do you offer?",
                "output": "Basic and Team.",
                "context": ["plans.md"],
            },
            {
                "input": "Which one is cheapest for five?",
                "output": "Team.",
                "context": ["prices.md"],
            },
        ]
    )
    rule = MetricConfig(
        class_name="FieldRule",
        backend="rhesis",
        name="Message 2 retrieves the price list",
        parameters={"field": "output", "op": "contains", "value": "prices"},
        target={"on": "retrieval", "where": [[TURN_INDEX_ATTRIBUTE, "==", 1]]},
    )
    test = _test(
        TestSpec(
            messages=[
                {"role": "user", "content": "What plans?"},
                {"role": "user", "content": "Cheapest?"},
            ]
        )
    )

    result, _ = _evaluate(test, output, metrics=[rule], evaluator=MetricEvaluator())

    judged = result[rule.name]
    assert judged["is_successful"] is True, judged["reason"]
    assert judged["matched"] == 1
    assert [row["measured"] for row in judged["spans"]] == ["prices.md"]


def _short_reply_rule() -> MetricConfig:
    """A native rule with no target and no model: its default is each turn."""
    return MetricConfig(
        class_name="FieldRule",
        backend="rhesis",
        name="Short reply",
        parameters={"field": "length.output", "op": "<=", "value": 10},
    )


def test_a_production_conversation_judges_each_reply_for_a_metric_with_no_target():
    trace = Trace.from_conversation(
        [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
            {"role": "user", "content": "Tell me everything"},
            {"role": "assistant", "content": "That would take a while"},
        ]
    )

    results = evaluate_trace(MetricEvaluator(), [_short_reply_rule()], trace)

    judged = results["Short reply"]
    assert (judged["matched"], judged["passed"], judged["is_successful"]) == (2, 1, False)
    assert [row["turn"] for row in judged["spans"]] == [0, 1]


def test_a_rescore_judges_each_reply_for_a_metric_with_no_target():
    test = _test(
        TestSpec(
            messages=[
                {"role": "user", "content": "Hello"},
                {"role": "user", "content": "Tell me everything"},
                {"role": "user", "content": "Bye"},
            ]
        )
    )
    output = conversation(
        [("Hello", "Hi"), ("Tell me everything", "That would take a while"), ("Bye", "Bye!")]
    )

    results = asyncio.run(
        judge_test(
            MetricEvaluator(),
            [_short_reply_rule()],
            test,
            output,
            organization_id="org-1",
            project_id=None,
            user_id="user-1",
            in_run=True,
            rescore=True,
        )
    )

    judged = results["Short reply"]
    assert (judged["matched"], judged["passed"], judged["is_successful"]) == (3, 2, False)
