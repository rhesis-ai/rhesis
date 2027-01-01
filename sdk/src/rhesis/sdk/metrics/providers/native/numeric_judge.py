from dataclasses import fields
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field

from rhesis.sdk.async_utils import run_sync
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.arguments import evaluation_arguments
from rhesis.sdk.metrics.base import MetricResult, MetricType, ScoreType
from rhesis.sdk.metrics.constants import OPERATOR_MAP, ThresholdOperator
from rhesis.sdk.metrics.expectations import ExpectationsLike
from rhesis.sdk.metrics.mentions import missing
from rhesis.sdk.metrics.providers.native.base import JudgeBase
from rhesis.sdk.metrics.providers.native.configs import JudgeInput, NumericJudgeConfig
from rhesis.sdk.metrics.providers.native.evaluation_patterns import NumericEvaluationMixin
from rhesis.sdk.metrics.providers.native.rules import NO_CONTEXT, rule_not_applicable
from rhesis.sdk.metrics.providers.native.span_references import (
    SPAN_REFERENCE_INSTRUCTION,
    SpanReferences,
    with_citations,
)
from rhesis.sdk.metrics.providers.native.turn_references import (
    TURN_REFERENCE_INSTRUCTION,
    TurnReferences,
)
from rhesis.sdk.models.base import BaseLLM

SCORE_TYPE = ScoreType.NUMERIC


class NumericScoreResponse(BaseModel):
    """Model for structured numeric response from LLM evaluation."""

    score: float = Field(description="Evaluation score")
    reason: str = Field(description="Explanation for the score", default="")


class NumericTurnScoreResponse(NumericScoreResponse, TurnReferences):
    """``NumericScoreResponse`` plus the turns cited, for scoring a conversation."""


class NumericSpanScoreResponse(NumericScoreResponse, SpanReferences):
    """``NumericScoreResponse`` plus the spans cited, for a judge reading the trace."""


class NumericJudge(JudgeBase, NumericEvaluationMixin):
    """
    A numeric metric that evaluates outputs based on a custom prompt template.
    Uses LLM to perform evaluation based on provided evaluation criteria.
    """

    TAKES_NAMES = True

    def __init__(
        self,
        evaluation_prompt: str,
        evaluation_steps: Optional[str] = None,
        reasoning: Optional[str] = None,
        evaluation_examples: Optional[str] = None,
        min_score: Optional[float] = None,
        max_score: Optional[float] = None,
        threshold: Optional[float] = None,
        threshold_operator: Union[ThresholdOperator, str] = ThresholdOperator.GREATER_THAN_OR_EQUAL,
        name: Optional[str] = None,
        description: Optional[str] = None,
        metric_type: Optional[Union[str, MetricType]] = None,
        target: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[Union[str, BaseLLM]] = None,
        id: Optional[str] = None,
        judge_input: Union[JudgeInput, str] = JudgeInput.INPUT_OUTPUT,
        trace_text_max_chars: Optional[int] = None,
        requires_ground_truth: Optional[bool] = False,
        requires_context: Optional[bool] = False,
        **kwargs,
    ):
        """
        Initialize the numeric prompt metric.

        Args:
            name (str): Unique name for this metric instance
            evaluation_prompt (str): The main evaluation criteria and instructions for the LLM
            evaluation_steps (str): Step-by-step process the LLM should follow for evaluation
            reasoning (str): Guidelines for the LLM's reasoning process during evaluation
            evaluation_examples (str, optional): Examples to guide the LLM's evaluation.
                Defaults to empty string.
            min_score (Optional[float], optional): Minimum possible score for evaluation.
                If provided, max_score must also be provided. Defaults to None (uses 0.0).
            max_score (Optional[float], optional): Maximum possible score for evaluation.
                If provided, min_score must also be provided. Defaults to None (uses 1.0).
            threshold (Optional[float], optional): Score threshold for determining success.
                If None, defaults to midpoint between min_score and max_score. Defaults to None.
            threshold_operator (Union[ThresholdOperator, str], optional): Operator for comparing
                score to threshold. Can be a ThresholdOperator enum or string. Defaults to None.
            target (Optional[Union[str, Dict[str, Any]]], optional): What the metric judges in
                a trace, such as "turn" or {"on": "tool_call", "name": "issue_refund"}. Kept
                with the metric when it is pushed. Defaults to the metric's own default.
            model (Optional[str], optional): The language model to use for evaluation.
                If None, uses the default model. Defaults to None.
            judge_input (Union[JudgeInput, str], optional): What the judge reads: the input
                and output ("input_output"), or the unit's trace as numbered spans ("trace"),
                citing the spans its score rests on. Defaults to "input_output".
            trace_text_max_chars (Optional[int], optional): The most characters of trace
                text, from 1,000 to 200,000. Defaults to 40,000.
            requires_ground_truth (bool, optional): Whether a test needs an expected response for
                this metric to judge it. Defaults to False.
            requires_context (bool, optional): Whether this metric is not applicable when no
                retrieved context was recorded. Defaults to False.
            **kwargs: Additional keyword arguments passed to the base class

        Raises:
            ValueError: If only min_score or only max_score is provided (both required together)
            ValueError: If threshold is outside the [min_score, max_score] range
            ValueError: If threshold_operator string is invalid
        """
        self.config = NumericJudgeConfig(
            evaluation_prompt=evaluation_prompt,
            evaluation_steps=evaluation_steps,
            reasoning=reasoning,
            evaluation_examples=evaluation_examples,
            min_score=min_score,
            max_score=max_score,
            threshold=threshold,
            threshold_operator=threshold_operator,
            name=name,
            description=description,
            metric_type=metric_type,
            target=target,
            score_type=SCORE_TYPE,
            class_name=self.__class__.__name__,
            id=id,
            judge_input=judge_input,
            trace_text_max_chars=trace_text_max_chars,
            requires_ground_truth=requires_ground_truth,
            requires_context=requires_context,
        )
        super().__init__(config=self.config, model=model)

        self.min_score = self.config.min_score
        self.max_score = self.config.max_score
        self.threshold = self.config.threshold
        self.threshold_operator = self.config.threshold_operator

        # Set up Jinja environment
        self._setup_jinja_environment()

    def _get_prompt_template(
        self,
        input: str,
        output: str,
        expected_output: str,
        context: Optional[List[str]] = None,
        **additional_template_vars,
    ) -> str:
        """
        Generate the prompt to be sent to the LLM using a Jinja template.

        This method uses the base class implementation with numeric-specific template variables.

        Args:
            input (str): The input query/question
            output (str): The system output/response
            expected_output (str): The expected or reference output
            context (Optional[List[str]], optional): List of context chunks used for the response.
                Defaults to None.

        Returns:
            str: The rendered prompt template ready to be sent to the LLM
        """
        return super()._get_prompt_template(
            input=input,
            output=output,
            expected_output=expected_output,
            context=context,
            min_score=self.min_score,
            max_score=self.max_score,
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
        """
        Evaluate the output using the LLM with the custom prompt template.

        This method generates a comprehensive evaluation prompt using the Jinja2 template
        system, sends it to the configured LLM, and returns a structured result with the
        numeric score and detailed evaluation information.

        Args:
            input: The input posed to the system. Read from the trace when not passed.
            output: The system's response. Read from the trace when not passed; for a
                conversation, the transcript.
            trace: What happened. The judge shows its context, tool calls and metadata. Built
                from ``input`` and ``output`` when not passed, and from ``context=``,
                ``tool_calls=``, ``metadata=`` or ``conversation=`` when those are passed.
            expectations: What should have happened; ``response`` is the answer the test wants.
                A string is read as the expected response.

        On a conversation the judge also returns ``relevant_turns``. A judge reading the trace
        returns ``relevant_spans`` instead, and on a conversation the turns those spans sit in.

        Returns:
            MetricResult: The evaluation result containing:
                - score (float): The numeric score returned by the LLM
                  (within min_score to max_score)
                - details (Dict[str, Any]): Detailed evaluation information including:
                    - score: The numeric score
                    - score_type: "numeric"
                    - prompt: The full evaluation prompt sent to the LLM
                    - reason: The LLM's reasoning for the score
                    - is_successful: Whether the score meets the threshold criteria
                    - threshold_operator: The operator used for threshold comparison
                    - min_score: Minimum possible score
                    - max_score: Maximum possible score
                    - threshold: The threshold value for success
                    - error: Error message if evaluation failed
                    - exception_type: Type of exception if evaluation failed
                    - exception_details: Detailed exception information if evaluation failed

        Raises:
            ValueError: If the metric requires an expected response and none was provided

        Note:
            The method handles various error conditions gracefully, returning error scores
            with detailed information rather than raising exceptions for LLM-related issues.
            Only ground truth validation errors are raised as exceptions.
        """
        if reason := missing(self.names, expectations):
            return rule_not_applicable(reason)
        expected = expectations.response if expectations else None
        input, output, template_vars, rendered = self._judge_vars(trace, input, output)
        context = template_vars.pop("context")
        template_vars["expected_text"] = self._expected_text(trace, expectations)
        template_vars["goal_place"] = (
            'the "Conversation Goal" below'
            if template_vars.get("conversation_turns")
            else self._goal_place(trace)
        )
        self._validate_evaluate_inputs(input, output, expected, context)
        if self.requires_context and not context:
            return rule_not_applicable(NO_CONTEXT)

        prompt = self._get_prompt_template(input, output, expected or "", context, **template_vars)

        if rendered is not None:
            result = await self._a_execute_numeric_evaluation(
                prompt=prompt + SPAN_REFERENCE_INSTRUCTION,
                response_schema=NumericSpanScoreResponse,
            )
            return with_citations(result, rendered, trace)
        if not trace.is_conversation:
            return await self._a_execute_numeric_evaluation(
                prompt=prompt, response_schema=NumericScoreResponse
            )
        return await self._a_execute_numeric_evaluation(
            prompt=prompt + TURN_REFERENCE_INSTRUCTION, response_schema=NumericTurnScoreResponse
        )

    def _evaluate_score(self, score: float) -> bool:
        """
        Evaluate if a score meets the success criteria for numeric metrics.

        This method applies the threshold operator to compare the score against the threshold.

        Args:
            score (float): The score to evaluate
            threshold (float): The threshold value for comparison
            threshold_operator (ThresholdOperator): The operator to use for comparison

        Returns:
            bool: True if the score meets the threshold criteria, False otherwise
        """
        threshold_operator = OPERATOR_MAP[self.threshold_operator]
        result = threshold_operator(score, self.threshold)
        return result

    @classmethod
    def from_dict(cls, config: Dict[str, Any]) -> "NumericJudge":
        """Create a metric from a dictionary."""
        # Get all field names from the dataclass
        valid_fields = {field.name for field in fields(NumericJudgeConfig)}

        # Filter config to only include keys that exist in the dataclass
        filtered_config = {k: v for k, v in config.items() if k in valid_fields}

        return cls.from_config(NumericJudgeConfig(**filtered_config))
