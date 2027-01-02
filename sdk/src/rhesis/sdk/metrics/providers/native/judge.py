"""``Judge``: a model that scores what an application did, against written criteria."""

from dataclasses import fields
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field

from rhesis.sdk.async_utils import run_sync
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.arguments import evaluation_arguments
from rhesis.sdk.metrics.base import MetricResult, ScoreType
from rhesis.sdk.metrics.constants import ThresholdOperator
from rhesis.sdk.metrics.expectations import Expectations, ExpectationsLike
from rhesis.sdk.metrics.mentions import missing
from rhesis.sdk.metrics.providers.native.base import JudgeBase
from rhesis.sdk.metrics.providers.native.categorical_scorers import Evidence, scorer_for
from rhesis.sdk.metrics.providers.native.configs import JudgeConfig, JudgeInput
from rhesis.sdk.metrics.providers.native.evaluation_patterns import NumericEvaluationMixin
from rhesis.sdk.metrics.providers.native.rules import rule_not_applicable
from rhesis.sdk.metrics.providers.native.span_references import (
    SPAN_REFERENCE_INSTRUCTION,
    SpanReferences,
    with_citations,
)
from rhesis.sdk.metrics.providers.native.turn_references import (
    TURN_REFERENCE_INSTRUCTION,
    TurnReferences,
)
from rhesis.sdk.models.base import BaseDecisionModel, BaseLLM


class NumericScoreResponse(BaseModel):
    """Model for structured numeric response from LLM evaluation."""

    score: float = Field(description="Evaluation score")
    reason: str = Field(description="Explanation for the score", default="")


class NumericTurnScoreResponse(NumericScoreResponse, TurnReferences):
    """``NumericScoreResponse`` plus the turns cited, for scoring a conversation."""


class NumericSpanScoreResponse(NumericScoreResponse, SpanReferences):
    """``NumericScoreResponse`` plus the spans cited, for a judge reading the trace."""


class Judge(JudgeBase, NumericEvaluationMixin):
    """A model that scores the output against ``evaluation_prompt``.

    Give it ``categories`` and ``passing_categories`` to answer with a category. Without them
    it answers with a score from ``min_score`` to ``max_score``, compared with ``threshold``.
    A decision model (e.g. Jev) can judge too when it answers with a category.

    ``Metric(...)`` makes one, and checks the settings first.
    """

    # Of any judge; one that answers with a score takes text models only.
    SUPPORTED_MODEL_TYPES = (BaseLLM, BaseDecisionModel)
    TAKES_NAMES = True

    def __init__(
        self,
        evaluation_prompt: Optional[str],
        evaluation_steps: Optional[str] = None,
        reasoning: Optional[str] = None,
        evaluation_examples: Optional[str] = None,
        categories: Optional[List[str]] = None,
        passing_categories: Optional[Union[str, List[str]]] = None,
        min_score: Optional[float] = None,
        max_score: Optional[float] = None,
        threshold: Optional[float] = None,
        threshold_operator: Optional[Union[ThresholdOperator, str]] = None,
        score_type: Optional[Union[ScoreType, str]] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
        target: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[Union[BaseLLM, BaseDecisionModel, str]] = None,
        id: Optional[str] = None,
        judge_input: Union[JudgeInput, str] = JudgeInput.INPUT_OUTPUT,
        trace_text_max_chars: Optional[int] = None,
        requires_ground_truth: Optional[bool] = False,
        requires_context: Optional[bool] = False,
    ):
        """
        Args:
            evaluation_prompt: What to judge.
            evaluation_steps: The steps to judge by.
            reasoning: How to reason about the answer.
            evaluation_examples: Examples of good judgements.
            categories: The answers it can give, at least two.
            passing_categories: The answers that pass.
            min_score: The lowest score it can give, 0 by default.
            max_score: The highest score it can give, 1 by default.
            threshold: The score to compare with, halfway by default.
            threshold_operator: How to compare the score with it, ``>=`` by default.
            score_type: How it answers. Read from the other settings when not given; a stored
                metric says it, and the other kind's settings are then left out.
            name: The metric's name.
            description: What the metric is for.
            target: What it judges in a trace, such as ``"turn"`` or
                ``{"on": "tool_call", "name": "issue_refund"}``.
            model: The model that judges, or the default one.
            judge_input: What it reads: the input and output (``"input_output"``), or the unit's
                trace as numbered spans (``"trace"``), citing the spans its answer rests on.
            trace_text_max_chars: The most characters of trace text, from 1,000 to 200,000.
                Defaults to 40,000.
            requires_ground_truth: Whether a test needs an expected response to be judged.
            requires_context: Whether it is not applicable when no context was recorded.

        Raises:
            ValueError: If the settings of the way it answers are missing or don't fit together.
        """
        config = JudgeConfig(
            evaluation_prompt=evaluation_prompt,
            evaluation_steps=evaluation_steps,
            reasoning=reasoning,
            evaluation_examples=evaluation_examples,
            categories=categories,
            passing_categories=passing_categories,
            min_score=min_score,
            max_score=max_score,
            threshold=threshold,
            threshold_operator=threshold_operator,
            score_type=score_type,
            name=name,
            description=description,
            metric_type=self.METRIC_TYPE,
            target=target,
            class_name=self.__class__.__name__,
            id=id,
            judge_input=judge_input,
            trace_text_max_chars=trace_text_max_chars,
            requires_ground_truth=requires_ground_truth,
            requires_context=requires_context,
        )
        if not config.answers_by_category:
            self.SUPPORTED_MODEL_TYPES = (BaseLLM,)
        super().__init__(config=config, model=model)

        # Only the settings of the way it answers, so that setting another one is refused.
        if config.answers_by_category:
            self.categories = config.categories
            self.passing_categories = config.passing_categories
        else:
            self.min_score = config.min_score
            self.max_score = config.max_score
            self.threshold = config.threshold
            self.threshold_operator = config.threshold_operator

        self._setup_jinja_environment()

    @property
    def answers_by_category(self) -> bool:
        return self.config.answers_by_category

    def _get_prompt_template(
        self,
        input: str,
        output: str,
        expected_output: str,
        context: Optional[List[str]] = None,
        **additional_template_vars,
    ) -> str:
        """The prompt, with the answers the judge can give."""
        answers = (
            {"categories": self.categories, "passing_categories": self.passing_categories}
            if self.answers_by_category
            else {"min_score": self.min_score, "max_score": self.max_score}
        )
        return super()._get_prompt_template(
            input=input,
            output=output,
            expected_output=expected_output,
            context=context,
            **answers,
            **additional_template_vars,
        )

    @evaluation_arguments
    def evaluate(
        self,
        input: Optional[str] = None,
        output: Optional[str] = None,
        trace: Optional[Trace] = None,
        expectations: ExpectationsLike = None,
    ) -> MetricResult:
        return run_sync(
            self.a_evaluate(input=input, output=output, trace=trace, expectations=expectations)
        )

    @evaluation_arguments
    async def a_evaluate(
        self,
        input: Optional[str] = None,
        output: Optional[str] = None,
        trace: Optional[Trace] = None,
        expectations: ExpectationsLike = None,
    ) -> MetricResult:
        """Ask the model to judge the output.

        Args:
            input: The input posed to the system. Read from the trace when not passed.
            output: The system's response. Read from the trace when not passed; for a
                conversation, the transcript.
            trace: What happened. The judge shows its context, tool calls and metadata. Built
                from ``input`` and ``output`` when not passed, and from ``context=``,
                ``tool_calls=``, ``metadata=`` or ``conversation=`` when those are passed.
            expectations: What should have happened; ``response`` is the answer the test wants.
                A string is read as the expected response.

        Returns:
            MetricResult: The score or category, with ``reason``, ``is_successful``, ``prompt``
            and the settings it was compared with in ``details``. On a conversation a text
            model also returns ``relevant_turns``, and one reading the trace
            ``relevant_spans``. When the model fails, ``details`` holds ``error``. Without an
            expected response or context it requires, the result is not applicable.

        Raises:
            ValueError: If the input or output is not text, or the prompt can't be rendered.
        """
        if reason := missing(self.names, expectations):
            return rule_not_applicable(reason)
        expected = expectations.response if expectations else None
        input, output, shown, rendered = self._judge_vars(trace, input, output)
        context = shown.pop("context")
        self._validate_evaluate_inputs(input, output, expected, context)
        if skipped := self._nothing_to_judge(expected, context):
            return skipped

        judge = self._a_judge_category if self.answers_by_category else self._a_judge_score
        result = await judge(input, output, expected or "", context, shown, trace, expectations)
        return with_citations(result, rendered, trace) if rendered is not None else result

    async def _a_judge_score(
        self,
        input: str,
        output: str,
        expected: str,
        context: Optional[List[str]],
        shown: Dict[str, Any],
        trace: Trace,
        expectations: Optional[Expectations],
    ) -> MetricResult:
        goal_place = (
            'the "Conversation Goal" below'
            if shown.get("conversation_turns")
            else self._goal_place(trace)
        )
        prompt = self._get_prompt_template(
            input,
            output,
            expected,
            context,
            expected_text=self._expected_text(trace, expectations),
            goal_place=goal_place,
            **shown,
        )
        if shown.get("trace_text") is not None:
            prompt += SPAN_REFERENCE_INSTRUCTION
            schema = NumericSpanScoreResponse
        elif trace.is_conversation:
            prompt += TURN_REFERENCE_INSTRUCTION
            schema = NumericTurnScoreResponse
        else:
            schema = NumericScoreResponse
        return await self._a_execute_numeric_evaluation(prompt=prompt, response_schema=schema)

    async def _a_judge_category(
        self,
        input: str,
        output: str,
        expected: str,
        context: Optional[List[str]],
        shown: Dict[str, Any],
        trace: Trace,
        expectations: Optional[Expectations],
    ) -> MetricResult:
        trace_text = shown.get("trace_text")
        scorer = scorer_for(self)
        request = scorer.prepare(
            Evidence(
                input=input,
                output=output,
                expected_output=expected,
                context=context,
                metadata_text=shown["metadata_text"],
                tool_calls_text=shown["tool_calls_text"],
                cite_turns=trace.is_conversation and trace_text is None,
                trace_text=trace_text,
                span=shown.get("span"),
                expected_text=self._expected_text(trace, expectations),
                goal_place=self._goal_place(trace),
            )
        )
        details = self._get_base_details(request.prompt)
        details.update(
            {"categories": self.categories, "passing_categories": self.passing_categories}
        )
        try:
            verdict = await scorer.a_score(request)
        except Exception as e:
            return self._handle_evaluation_error(e, details, "error")
        details.update(
            {
                "score": verdict.score,
                "reason": verdict.reason,
                "is_successful": self._evaluate_score(verdict.score),
                **verdict.details,
            }
        )
        return MetricResult(score=verdict.score, details=details)

    def _evaluate_score(self, score: Union[float, str]) -> bool:
        """Whether the answer passes."""
        if self.answers_by_category:
            return score in self.passing_categories
        return super()._evaluate_score(score)

    @classmethod
    def from_dict(cls, config: Dict[str, Any]) -> "Judge":
        """Create a judge from a dictionary, such as what ``to_dict()`` returned."""
        known = {field.name for field in fields(JudgeConfig)}
        return cls.from_config(JudgeConfig(**{k: v for k, v in config.items() if k in known}))
