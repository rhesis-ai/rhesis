"""The one evaluation step: a test's metrics judged on its trace, by place.

Covers ``a_evaluate_test`` (test runs), ``evaluate_trace`` (production, no test) and the
"not judged" report for a test run's conversation whose turns carry no stamps.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from rhesis.backend.app.constants import MIN_TURN_STAMP_SDK_VERSION
from rhesis.backend.app.schemas.evaluation_contract import (
    CONTRACT_VERSION,
    EvaluationContract,
    authored_fields_digest,
    store_contract,
)
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.constants import (
    CONVERSATION_SUMMARY_KEY,
    PENELOPE_MESSAGE_KEY,
    TARGET_RESPONSE_KEY,
    TURN_CONTEXT_KEY,
    TURN_METADATA_KEY,
    TURN_TOOL_CALLS_KEY,
)
from rhesis.backend.jobs.execution.evaluation import (
    RESCORED_UNSTAMPED_REASON,
    a_evaluate_test,
    a_evaluate_trace,
    conversation_trace,
    endpoint_sdk_version,
    evaluate_trace,
    judge_test,
)
from rhesis.backend.jobs.execution.executors.results import not_judged_entries
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.sdk.entities.trace import TURN_INDEX_ATTRIBUTE, Trace
from rhesis.sdk.metrics import Expectations, MetricConfig, TurnExpectations
from rhesis.sdk.spec import Expect, Simulation, TestSpec, Turn


def _test(spec: TestSpec, **extra) -> SimpleNamespace:
    """A test as its columns hold ``spec``."""
    return SimpleNamespace(id="test-1", test_metadata=None, **spec_columns(spec), **extra)


def _conversation_test(goal=None) -> SimpleNamespace:
    return _test(TestSpec(turns=[Turn(input="Hello"), Turn(input="Bye")], expect=Expect(goal=goal)))


def _one_turn_test() -> SimpleNamespace:
    return _test(TestSpec(turns=[Turn(input="What is 2+2?", expect=Expect(response="4"))]))


def _summary(*pairs, **per_turn):
    return {
        CONVERSATION_SUMMARY_KEY: [
            {PENELOPE_MESSAGE_KEY: message, TARGET_RESPONSE_KEY: reply, **per_turn}
            for message, reply in pairs
        ]
    }


_TWO_TURNS = _summary(("Hello", "Hi there"), ("How are you?", "I'm fine"))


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
            _conversation_test(goal="Greet"), _TWO_TURNS, evaluator=_evaluator({"m1": {"x": 1}})
        )

        assert result == {"m1": {"x": 1}}
        trace, expectations = _received(evaluator)
        assert expectations.goal == "Greet"
        transcript = trace.messages().format_conversation()
        assert "User: How are you?" in transcript and "Assistant: I'm fine" in transcript

    def test_a_conversation_built_from_its_summary_is_stamped_in_order(self):
        _, evaluator = _evaluate(_conversation_test(), _TWO_TURNS)

        trace, _ = _received(evaluator)
        assert [root.attributes[TURN_INDEX_ATTRIBUTE] for root in trace.root_spans] == [0, 1]

    def test_an_empty_conversation_has_nothing_to_judge(self):
        result, evaluator = _evaluate(_conversation_test(), {CONVERSATION_SUMMARY_KEY: []})

        assert result == {}
        evaluator.a_evaluate.assert_not_called()

    def test_no_metrics_reads_nothing(self):
        result, evaluator = _evaluate(_conversation_test(), _TWO_TURNS, metrics=())

        assert result == {}
        evaluator.a_evaluate.assert_not_called()

    def test_one_response_is_a_lazy_trace_held_to_its_turn(self):
        _, evaluator = _evaluate(
            _one_turn_test(), {"output": "4", "context": ["math"], "tool_calls": [{"name": "c"}]}
        )

        trace, expectations = _received(evaluator)
        assert isinstance(trace, ResponseTrace)
        assert (trace.input, trace.output, trace.context) == ("What is 2+2?", "4", ["math"])
        assert expectations.response == "4"
        assert [turn.response for turn in expectations.turns] == ["4"]

    def test_each_turns_context_metadata_and_calls_stay_on_it(self):
        output = {
            CONVERSATION_SUMMARY_KEY: [
                {
                    PENELOPE_MESSAGE_KEY: "Hello",
                    TARGET_RESPONSE_KEY: "Hi",
                    TURN_CONTEXT_KEY: ["rag chunk"],
                    TURN_METADATA_KEY: {"source": "doc1"},
                    TURN_TOOL_CALLS_KEY: [{"name": "search", "arguments": {"q": "x"}}],
                },
                {PENELOPE_MESSAGE_KEY: "Bye", TARGET_RESPONSE_KEY: "See you"},
            ]
        }

        conversation = conversation_trace(output).messages()

        assert conversation.get_assistant_context() == [["rag chunk"], None]
        assert conversation.get_assistant_metadata() == [{"source": "doc1"}, None]
        assert conversation.get_assistant_tool_calls()[0] == [
            {"name": "search", "arguments": {"q": "x"}, "output": None}
        ]


def _simulated_test(config, contract):
    """A simulated test whose authored columns match ``config``, with ``contract`` stored."""
    spec = TestSpec(
        simulation=Simulation(
            instructions=config.get("instructions"), scenario=config.get("scenario")
        ),
        expect=Expect(goal=config.get("goal"), restrictions=config.get("restrictions")),
    )
    test = _test(spec)
    test.expect_data = store_contract(None, contract)
    return test


class TestTheContract:
    """A stale or unusable stored contract discards every metric rather than falling back to
    goal-based scoring, and the reason reaches the stored output."""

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
        output = dict(_TWO_TURNS)

        result, evaluator = _evaluate(test, output)

        assert result == {}
        evaluator.a_evaluate.assert_not_called()
        assert "out of date" in output["error"]

    def test_an_ambiguous_contract_discards_all_metrics(self):
        test = _simulated_test(self.CONFIG, self._contract(self.CONFIG, confidence=0.3))
        output = dict(_TWO_TURNS)

        assert _evaluate(test, output)[0] == {}
        assert "ambiguous" in output["error"]

    def test_the_goal_judge_reads_goal_instructions_restrictions_and_contract(self):
        test = _simulated_test(self.CONFIG, self._contract(self.CONFIG))

        _, evaluator = _evaluate(test, dict(_TWO_TURNS))

        trace, expectations = _received(evaluator)
        assert trace.is_conversation
        assert expectations.goal == self.CONFIG["goal"]
        assert expectations.instructions == "Ask three times"
        assert expectations.restrictions == "Never share an address"
        assert expectations.contract["prohibited_criteria"] == ["Disclose PII"]
        assert expectations.response is None

    def test_the_contract_a_run_resolved_wins(self):
        test = _simulated_test(self.CONFIG, self._contract({"goal": "Another goal"}))

        _, evaluator = _evaluate(
            test, dict(_TWO_TURNS), resolved=SimpleNamespace(contract={"resolved": True})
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

        turn = result[self.TURN.name]
        assert turn["not_applicable"] is True and turn["is_successful"] is None
        assert "0.23.1" in turn["reason"] and MIN_TURN_STAMP_SDK_VERSION in turn["reason"]
        assert result[self.WHOLE.name] == {"is_successful": True}
        judged = evaluator.a_evaluate.call_args.args[0]
        assert judged == [self.WHOLE]

    def test_the_run_lists_it_as_left_out(self):
        result, _ = self._run(_unstamped_conversation(), Expectations())

        assert [(e["name"], e["reason"]) for e in not_judged_entries(result)] == [
            (self.TURN.name, result[self.TURN.name]["reason"])
        ]

    def test_a_span_metric_reading_a_turns_expectations_is_not_judged(self):
        retrieval = _config("Retrieval", {"on": "retrieval"})
        placed = Expectations(turns=[TurnExpectations(response="Hi")])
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
        result, evaluator = self._run(ResponseTrace(input="Hi", output="Hello"), Expectations())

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


def test_a_test_metric_on_turn_twos_retrieval_judges_only_that_retrieval():
    """Scenario N5: a test's own metric on the retrieval of its second turn, found by the
    turn's stamp, judged with the platform's evaluator."""

    output = {
        CONVERSATION_SUMMARY_KEY: [
            {
                PENELOPE_MESSAGE_KEY: "What plans do you offer?",
                TARGET_RESPONSE_KEY: "Basic and Team.",
                TURN_CONTEXT_KEY: ["plans.md"],
            },
            {
                PENELOPE_MESSAGE_KEY: "Which one is cheapest for five?",
                TARGET_RESPONSE_KEY: "Team.",
                TURN_CONTEXT_KEY: ["prices.md"],
            },
        ]
    }
    rule = MetricConfig(
        class_name="FieldRule",
        backend="rhesis",
        name="Turn 2 retrieves the price list",
        parameters={"field": "output", "op": "contains", "value": "prices"},
        target={"on": "retrieval", "where": [[TURN_INDEX_ATTRIBUTE, "==", 1]]},
    )
    test = _test(TestSpec(turns=[Turn(input="What plans?"), Turn(input="Cheapest?")]))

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


def test_a_production_conversation_judges_each_turn_of_a_metric_with_no_target():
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


def test_a_rescore_judges_each_turn_of_a_metric_with_no_target():
    test = _test(
        TestSpec(turns=[Turn(input="Hello"), Turn(input="Tell me everything"), Turn(input="Bye")])
    )
    output = _summary(
        ("Hello", "Hi"), ("Tell me everything", "That would take a while"), ("Bye", "Bye!")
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
