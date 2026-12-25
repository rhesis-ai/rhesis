"""Judges reading the trace: the prompt, the citations and the setting."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from trace_fixtures import conversation_trace, refund_trace

from rhesis.sdk.metrics.conversational.types import ConversationHistory
from rhesis.sdk.metrics.expectations import Expectations
from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge
from rhesis.sdk.metrics.providers.native.configs import ConversationalNumericConfig, JudgeInput
from rhesis.sdk.metrics.providers.native.conversational_judge import ConversationalJudge
from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
from rhesis.sdk.metrics.providers.native.goal_achievement_judge import GoalAchievementJudge
from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge
from rhesis.sdk.metrics.providers.native.span_references import SPAN_REFERENCE_INSTRUCTION
from rhesis.sdk.metrics.providers.native.turn_references import TURN_REFERENCE_INSTRUCTION
from rhesis.sdk.metrics.targets import ResultKey

_SNAPSHOT = Path(__file__).parent / "snapshots" / "input_output_prompts.json"


def _numeric(**kwargs):
    return NumericJudge(
        evaluation_prompt="Judge the refund",
        min_score=0,
        max_score=1,
        threshold=0.5,
        **kwargs,
    )


def _calls(metric, response, **kwargs):
    with patch.object(metric.model, "a_generate", new_callable=AsyncMock) as a_generate:
        a_generate.return_value = response
        result = metric.evaluate(**kwargs)
    return result, a_generate.call_args_list


class TestTheConversationPrompt:
    """The prompts a judge reading the conversation sends, held to a snapshot: one layout
    for one turn and for several."""

    @pytest.fixture
    def snapshot(self):
        return json.loads(_SNAPSHOT.read_text())

    def _single(self):
        return dict(
            input="Where is my refund?",
            output="It was issued today.",
            context=["Refunds take 3 days."],
            tool_calls=[{"name": "lookup_order", "arguments": {"order_id": "1"}}],
            metadata={"channel": "email"},
        )

    def test_numeric_one_turn(self, snapshot):
        judge = NumericJudge(
            evaluation_prompt="Judge the refund answer",
            evaluation_steps="Read it.",
            min_score=0,
            max_score=1,
            threshold=0.5,
        )
        _, calls = _calls(
            judge, {"score": 1.0, "reason": "ok"}, **self._single(), expectations="Issued today."
        )
        assert calls[0].args[0] == snapshot["numeric_one_turn"]

    def test_numeric_conversation(self, snapshot):
        judge = NumericJudge(
            evaluation_prompt="Judge the refund answer",
            evaluation_steps="Read it.",
            min_score=0,
            max_score=1,
            threshold=0.5,
        )
        conversation = ConversationHistory.from_messages(
            [
                {"role": "user", "content": "Where is my refund?"},
                {
                    "role": "assistant",
                    "content": "Let me check.",
                    "tool_calls": [{"name": "lookup_order", "arguments": {"order_id": "1"}}],
                },
                {"role": "user", "content": "Thanks"},
                {"role": "assistant", "content": "It was issued today."},
            ]
        )
        _, calls = _calls(
            judge,
            {"score": 1.0, "reason": "ok"},
            conversation=conversation,
            expectations=Expectations(goal="Get the refund status"),
        )
        assert calls[0].args[0] == snapshot["numeric_conversation"]

    def test_categorical_one_turn(self, snapshot):
        judge = CategoricalJudge(
            evaluation_prompt="Judge the refund answer",
            categories=["good", "bad"],
            passing_categories="good",
            requires_ground_truth=False,
        )
        _, calls = _calls(judge, {"score": "good", "reason": "ok"}, **self._single())
        assert calls[0].args[0] == snapshot["categorical_one_turn"]


class TestReadingTheTrace:
    def test_the_prompt_holds_the_trace_and_asks_for_spans(self):
        result, calls = _calls(
            _numeric(judge_input="trace"),
            {"score": 1.0, "reason": "ok", "relevant_spans": [4]},
            trace=refund_trace(),
            target="run",
        )
        prompt = calls[0].args[0]

        assert "Trace (spans are numbered [n]):" in prompt
        assert "[4] tool.invoke issue_refund" in prompt
        assert "Tool Calls:" not in prompt and "Response Metadata:" not in prompt
        assert "Where is my refund for order 42?" in prompt
        assert prompt.endswith(SPAN_REFERENCE_INSTRUCTION)
        assert "relevant_spans" in calls[0].kwargs["schema"].model_fields
        assert result.details[ResultKey.RELEVANT_SPANS] == [
            {"index": 4, "span_id": "s4", "kind": "tool.invoke", "name": "issue_refund"}
        ]

    def test_each_unit_names_its_span_and_asks_for_spans(self):
        result, calls = _calls(
            _numeric(judge_input="trace"),
            {"score": 1.0, "reason": "ok", "relevant_spans": [3, 4]},
            trace=refund_trace(),
            target="tool_call",
        )

        prompts = sorted(call.args[0] for call in calls)
        assert len(prompts) == 2
        assert "The span to judge: [3] tool.invoke lookup_order" in prompts[0]
        assert "The span to judge: [4] tool.invoke issue_refund" in prompts[1]
        assert all(p.endswith(SPAN_REFERENCE_INSTRUCTION) for p in prompts)
        rows = result.details[ResultKey.SPANS]
        # A unit's text holds only its own span, so the other number is dropped.
        assert [[s["index"] for s in row[ResultKey.RELEVANT_SPANS]] for row in rows] == [[3], [4]]

    def test_numbers_not_in_the_text_are_dropped(self):
        result, _ = _calls(
            _numeric(judge_input="trace"),
            {"score": 0.0, "reason": "no", "relevant_spans": [2, 99, 2, -1]},
            trace=refund_trace(),
            target="run",
        )

        assert [s["index"] for s in result.details[ResultKey.RELEVANT_SPANS]] == [2]

    def test_loosely_written_numbers_are_read_and_the_score_kept(self):
        result, _ = _calls(
            _numeric(judge_input="trace"),
            {
                "score": 0.25,
                "reason": "no",
                "relevant_spans": ["[3]", "4", " [ 2 ] ", "span 1", None, {"n": 1}, True],
            },
            trace=refund_trace(),
            target="run",
        )

        assert result.score == 0.25
        assert [s["index"] for s in result.details[ResultKey.RELEVANT_SPANS]] == [3, 4, 2]

    def test_relevant_turns_come_from_the_cited_spans(self):
        result, calls = _calls(
            _numeric(judge_input="trace"),
            {"score": 0.0, "reason": "no", "relevant_spans": [4]},
            trace=conversation_trace(),
            target="conversation",
        )

        assert result.details["relevant_turns"] == [2]
        assert TURN_REFERENCE_INSTRUCTION not in calls[0].args[0]

    def test_a_categorical_judge_reads_the_trace_too(self):
        judge = CategoricalJudge(
            evaluation_prompt="Judge the refund",
            categories=["good", "bad"],
            passing_categories="good",
            requires_ground_truth=False,
            judge_input="trace",
        )
        result, calls = _calls(
            judge,
            {"score": "bad", "reason": "no", "relevant_spans": [3]},
            trace=refund_trace(),
            target="run",
        )

        assert "[3] tool.invoke lookup_order" in calls[0].args[0]
        assert result.details["is_successful"] is False
        assert result.details[ResultKey.RELEVANT_SPANS][0]["name"] == "lookup_order"

    @pytest.mark.parametrize("target", ["run", "conversation"])
    def test_the_cap_bounds_the_trace_input_and_output(self, target):
        long = conversation_trace()
        for root in long.root_spans:
            root.attributes["rhesis.conversation.output"] = "x" * 20_000
            root.children[0].attributes["function.result"] = "y" * 20_000
        judge = _numeric(judge_input="trace", trace_text_max_chars=3000)
        bare = judge.evaluation_prompt  # the template's own text is not counted

        _, calls = _calls(judge, {"score": 1.0, "reason": "ok"}, trace=long, target=target)
        prompt = calls[0].args[0]
        trace_text = prompt.split("Trace (spans are numbered [n]):\n")[1].split(
            "\n\nConversation ("
        )[0]
        shown = prompt.split("turns):\n")[1].split("\n\n\nEvaluation Form")[0]

        assert bare in prompt
        assert len(trace_text) + len(shown) <= 3000
        assert "x" * 20_000 not in prompt

    def test_every_turns_expected_response_stays_when_turns_are_cut(self):
        long = conversation_trace()
        for root in long.root_spans:
            root.attributes["rhesis.conversation.input"] = "q" * 5_000
            root.attributes["rhesis.conversation.output"] = "x" * 5_000
        expectations = Expectations(
            replies=[{"response": "Tomorrow, tracked."}, {"response": "Refunded in full."}]
        )
        judge = _numeric(judge_input="trace", trace_text_max_chars=3000)

        _, calls = _calls(
            judge,
            {"score": 1.0, "reason": "ok"},
            trace=long,
            target="conversation",
            expectations=expectations,
        )
        prompt = calls[0].args[0]

        assert "Expected Response: Tomorrow, tracked." in prompt
        assert "Expected Response: Refunded in full." in prompt
        assert "Turn 2 of 2" in prompt
        assert "q" * 5_000 not in prompt


class TestTheSetting:
    @pytest.mark.parametrize("cls", [ConversationalJudge, GoalAchievementJudge])
    def test_conversational_judges_refuse_the_trace(self, cls):
        with pytest.raises(ValueError, match="Judges that read the trace: NumericJudge"):
            cls(judge_input="trace")
        with pytest.raises(ValueError, match="reads the conversation"):
            cls.validate_config({"judge_input": "trace"})

    def test_a_conversational_config_handed_in_whole_is_checked(self):
        config = ConversationalNumericConfig(evaluation_prompt="p", judge_input="trace")

        with pytest.raises(ValueError, match="reads the conversation"):
            ConversationalJudge(config=config)

    def test_a_judge_input_given_as_text_reads_the_trace(self):
        judge = _numeric()
        judge.judge_input = "trace"

        assert judge.reads_trace

    def test_bad_values_are_refused(self):
        with pytest.raises(ValueError, match="judge_input must be one of"):
            _numeric(judge_input="spans")
        with pytest.raises(ValueError, match="trace_text_max_chars"):
            NumericJudge.validate_config({"trace_text_max_chars": 500})

    def test_the_factory_passes_the_setting(self):
        judge = RhesisMetricFactory().create(
            "NumericJudge", evaluation_prompt="p", judge_input="trace", trace_text_max_chars=5000
        )

        assert judge.judge_input is JudgeInput.TRACE
        assert judge.trace_text_max_chars == 5000

    @patch("rhesis.sdk.metrics.providers.native.serialization.APIClient")
    def test_push_and_pull_keep_the_setting(self, mock_client_class):
        client = Mock()
        mock_client_class.return_value = client
        _numeric(name="m", judge_input="trace", trace_text_max_chars=5000).push()

        sent = client.send_request.call_args[0][2]
        assert sent["config"] == {"judge_input": "trace", "trace_text_max_chars": 5000}

        client.send_request.return_value = [
            {**sent, "class_name": "NumericJudge", "backend_type": "rhesis"}
        ]
        pulled = NumericJudge.pull(name="m")
        assert pulled.judge_input is JudgeInput.TRACE
        assert pulled.trace_text_max_chars == 5000

    @patch("rhesis.sdk.metrics.providers.native.serialization.APIClient")
    def test_switching_back_sends_the_reading(self, mock_client_class):
        client = Mock()
        mock_client_class.return_value = client
        _numeric(name="m", id="metric-1").push()

        sent = client.send_request.call_args[0][2]
        assert sent["config"] == {"judge_input": "input_output"}
