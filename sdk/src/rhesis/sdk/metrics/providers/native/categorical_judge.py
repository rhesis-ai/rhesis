from dataclasses import fields
from typing import Any, Dict, List, Optional, Union

from rhesis.sdk.async_utils import run_sync
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.arguments import evaluation_arguments
from rhesis.sdk.metrics.base import MetricResult, MetricType, ScoreType
from rhesis.sdk.metrics.expectations import ExpectationsLike
from rhesis.sdk.metrics.mentions import missing
from rhesis.sdk.metrics.providers.native.base import JudgeBase
from rhesis.sdk.metrics.providers.native.categorical_scorers import Evidence, scorer_for
from rhesis.sdk.metrics.providers.native.configs import CategoricalJudgeConfig, JudgeInput
from rhesis.sdk.metrics.providers.native.rules import NO_CONTEXT, rule_not_applicable
from rhesis.sdk.metrics.providers.native.span_references import with_citations
from rhesis.sdk.models.base import BaseDecisionModel, BaseLLM

METRIC_TYPE = MetricType.RAG
SCORE_TYPE = ScoreType.CATEGORICAL


class CategoricalJudge(JudgeBase):
    """
    A generic metric that evaluates outputs based on a custom prompt template.
    Uses LLM to perform evaluation based on provided evaluation criteria.
    Can also judge with a decision model (e.g. Jev), which picks the category directly.
    """

    SUPPORTED_MODEL_TYPES = (BaseLLM, BaseDecisionModel)
    TAKES_NAMES = True

    def __init__(
        self,
        categories: Optional[List[str]] = None,
        passing_categories: Optional[Union[str, List[str]]] = None,
        evaluation_steps: Optional[str] = None,
        reasoning: Optional[str] = None,
        evaluation_examples: Optional[str] = None,
        evaluation_prompt: Optional[str] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
        model: Optional[Union[BaseLLM, BaseDecisionModel, str]] = None,
        requires_ground_truth: bool = False,
        requires_context: bool = False,
        target: Optional[Union[str, Dict[str, Any]]] = None,
        id: Optional[str] = None,
        judge_input: Union[JudgeInput, str] = JudgeInput.INPUT_OUTPUT,
        trace_text_max_chars: Optional[int] = None,
    ):
        """
        Initialize the categorical prompt metric.

        Args:
            name (str): Unique name for this metric instance
            evaluation_prompt (str): The main evaluation criteria and instructions for the LLM
            evaluation_steps (str): Step-by-step process the LLM should follow for evaluation
            reasoning (str): Guidelines for the LLM's reasoning process during evaluation
            categories (List[str]): List of valid categories the LLM can return.
                Must contain at least 2 scores.
            passing_categories (Union[str, List[str]]): Category(s) considered successful/passing.
                Can be a single string or list of strings. All values must be present in
                categories.
            evaluation_examples (str, optional): Examples to guide the LLM's evaluation.
                Defaults to empty string.
            model (Optional[str], optional): The language model to use for evaluation.
                If None, uses the default model. Defaults to None.
            requires_ground_truth (bool, optional): Whether a test needs an expected response for
                this metric to judge it. Defaults to False.
            requires_context (bool, optional): Whether this metric requires context chunks
                for evaluation. Defaults to False.
            target (Optional[Union[str, Dict[str, Any]]], optional): What the metric judges in
                a trace, such as "turn" or {"on": "tool_call", "name": "issue_refund"}. Kept
                with the metric when it is pushed. Defaults to the metric's own default.
            judge_input (Union[JudgeInput, str], optional): What the judge reads: the input
                and output ("input_output"), or the unit's trace as numbered spans ("trace"),
                citing the spans its score rests on. Defaults to "input_output".
            trace_text_max_chars (Optional[int], optional): The most characters of trace
                text, from 1,000 to 200,000. Defaults to 40,000.

        Raises:
            ValueError: If categories has fewer than 2 items
            ValueError: If passing_categories is not a string or list
            ValueError: If passing_categories contains values not in categories
            ValueError: If the number of passing_categories exceeds categories
        """
        self.config = CategoricalJudgeConfig(
            categories=categories,
            passing_categories=passing_categories,
            evaluation_steps=evaluation_steps,
            reasoning=reasoning,
            evaluation_examples=evaluation_examples,
            evaluation_prompt=evaluation_prompt,
            name=name,
            description=description,
            score_type=SCORE_TYPE,
            metric_type=METRIC_TYPE,
            requires_ground_truth=requires_ground_truth,
            requires_context=requires_context,
            target=target,
            class_name=self.__class__.__name__,
            id=id,
            judge_input=judge_input,
            trace_text_max_chars=trace_text_max_chars,
        )

        super().__init__(config=self.config, model=model)

        self.categories = self.config.categories
        self.passing_categories = self.config.passing_categories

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

        This method uses the base class implementation with categorical-specific template variables.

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
            categories=self.categories,
            passing_categories=self.passing_categories,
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
        categorical score and detailed evaluation information.

        Args:
            input: The input posed to the system. Read from the trace when not passed.
            output: The system's response. Read from the trace when not passed; for a
                conversation, the transcript.
            trace: What happened. The judge shows its context, tool calls and metadata. Built
                from ``input`` and ``output`` when not passed, and from ``context=``,
                ``tool_calls=``, ``metadata=`` or ``conversation=`` when those are passed.
            expectations: What should have happened; ``response`` is the answer the test wants.
                A string is read as the expected response.

        On a conversation a text judge also returns ``relevant_turns``. A text judge reading
        the trace returns ``relevant_spans`` instead.

        Returns:
            MetricResult: The evaluation result containing:
                - score (str): The categorical score returned by the LLM (one of categories)
                - details (Dict[str, Any]): Detailed evaluation information including:
                    - score: The categorical score
                    - score_type: "categorical"
                    - prompt: The full evaluation prompt sent to the LLM
                    - reason: The LLM's reasoning for the score
                    - is_successful: Whether the score meets the success criteria
                    - categories: List of valid categories
                    - passing_categories: List of passing categories
                    - error: Error message if evaluation failed
                    - exception_type: Type of exception if evaluation failed
                    - exception_details: Detailed exception information if evaluation failed

        Raises:
            ValueError: If input is empty or not a string
            ValueError: If output is not a string
            ValueError: If the metric requires an expected response and none was provided
            ValueError: If template rendering fails
            ValueError: If LLM response validation fails

        Note:
            The method handles various error conditions gracefully, returning error scores
            with detailed information rather than raising exceptions for LLM-related issues.
            Only input validation errors are raised as exceptions.
        """
        if reason := missing(self.names, expectations):
            return rule_not_applicable(reason)
        expected = expectations.response if expectations else None
        input, output, template_vars, rendered = self._judge_vars(trace, input, output)
        context = template_vars["context"]
        self._validate_evaluate_inputs(input, output, expected, context)
        if self.requires_context and not context:
            return rule_not_applicable(NO_CONTEXT)

        scorer = scorer_for(self)
        request = scorer.prepare(
            Evidence(
                input=input,
                output=output,
                expected_output=expected or "",
                context=context,
                metadata_text=template_vars["metadata_text"],
                tool_calls_text=template_vars["tool_calls_text"],
                cite_turns=trace.is_conversation and rendered is None,
                trace_text=template_vars.get("trace_text"),
                span=template_vars.get("span"),
                expected_text=self._expected_text(trace, expectations),
                goal_place=self._goal_place(trace),
            )
        )

        details = self._get_base_details(request.prompt)
        details.update(
            {
                "categories": self.categories,
                "passing_categories": self.passing_categories,
            }
        )

        try:
            verdict = await scorer.a_score(request)
            details.update(
                {
                    "score": verdict.score,
                    "reason": verdict.reason,
                    "is_successful": self._evaluate_score(
                        score=verdict.score,
                        passing_categories=self.passing_categories,  # type: ignore[arg-type]
                    ),
                    **verdict.details,
                }
            )
            result = MetricResult(score=verdict.score, details=details)
            return with_citations(result, rendered, trace) if rendered else result

        except Exception as e:
            return self._handle_evaluation_error(e, details, "error")

    def _evaluate_score(self, score: str, passing_categories: List[str]) -> bool:
        """
        Evaluate if a score meets the success criteria for categorical metrics.

        This method checks if the provided score is present in the list of passing categories.

        Args:
            score (str): The score to evaluate
            passing_categories (List[str]): List of categories considered passing

        Returns:
            bool: True if the score is in passing_categories, False otherwise
        """
        result = score in passing_categories
        return result

    @classmethod
    def from_dict(cls, config: Dict[str, Any]) -> "CategoricalJudge":
        """Create a metric from a dictionary."""
        # Get all field names from the dataclass
        valid_fields = {field.name for field in fields(CategoricalJudgeConfig)}

        # Filter config to only include keys that exist in the dataclass
        filtered_config = {k: v for k, v in config.items() if k in valid_fields}

        return cls.from_config(CategoricalJudgeConfig(**filtered_config))
