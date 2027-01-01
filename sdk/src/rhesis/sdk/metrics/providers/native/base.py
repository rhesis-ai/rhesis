import json
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, TypeVar, Union

from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.base import BaseMetric, MetricResult
from rhesis.sdk.metrics.expectations import Expectations
from rhesis.sdk.metrics.mentions import (
    MENTIONING_TEXT,
    Mention,
    expected_text,
    fill,
    mentions,
)
from rhesis.sdk.metrics.providers.native.configs import (
    BaseJudgeConfig,
    JudgeInput,
    check_judge_settings,
)
from rhesis.sdk.metrics.providers.native.rules import (
    NO_CONTEXT,
    NO_EXPECTED_RESPONSE,
    has_documents,
    rule_not_applicable,
)
from rhesis.sdk.metrics.providers.native.serialization import BackendSyncMixin, SerializationMixin
from rhesis.sdk.metrics.providers.native.shared_utils import (
    get_base_details,
    handle_evaluation_error,
    setup_jinja_environment,
)
from rhesis.sdk.metrics.trace_text import (
    FIELD_MAX_CHARS,
    TRACE_TEXT_MAX_CHARS,
    TraceText,
    cut_text,
    render_trace,
    unit_span,
)
from rhesis.sdk.models.base import BaseLLM

# Type variable for generic return types
T = TypeVar("T", bound="JudgeBase")


class JudgeBase(BaseMetric, SerializationMixin, BackendSyncMixin):
    """
    A generic metric that evaluates outputs based on a custom prompt template.
    Uses LLM to perform evaluation based on provided evaluation criteria.
    """

    MODEL_CALLS_PER_UNIT: ClassVar[Optional[int]] = 1
    TAKES_NAMES: ClassVar[bool] = False
    """Whether its text can name expected values (``rhesis.sdk.metrics.mentions``)."""

    def __init__(self, config: BaseJudgeConfig, model: Optional[Union[BaseLLM, str]] = None):
        self.config = config
        super().__init__(config=self.config, model=model)
        self.evaluation_prompt = self.config.evaluation_prompt
        self.evaluation_steps = self.config.evaluation_steps
        self.reasoning = self.config.reasoning
        self.evaluation_examples = self.config.evaluation_examples
        self.judge_input = JudgeInput(self.config.judge_input)
        self.trace_text_max_chars = self.config.trace_text_max_chars

    @property
    def names(self) -> List[Mention]:
        """The expected values its text names."""
        if not self.TAKES_NAMES:
            return []
        return mentions(getattr(self, key) for key in MENTIONING_TEXT)

    def _filled(self, goal: Optional[str] = None) -> Dict[str, Optional[str]]:
        """Its texts as the model reads them; ``goal`` is where the prompt shows the goal."""
        texts = {key: getattr(self, key) for key in MENTIONING_TEXT}
        if not self.TAKES_NAMES:
            return texts
        return {key: fill(text, goal) for key, text in texts.items()}

    def _goal_place(self, trace: Trace) -> Optional[str]:
        """Where the prompt already has the goal: a conversation's input is its goal."""
        return 'the "Input Query" below, which is the goal' if trace.is_conversation else None

    def _expected_text(self, trace: Trace, expectations: Optional[Expectations]) -> Optional[str]:
        if not expectations:
            return None
        goal_shown = trace.is_conversation
        return expected_text(self.names, expectations, goal_shown) or None

    def evaluate(self, *args, **kwargs) -> MetricResult:
        raise NotImplementedError("Subclasses should override this method")

    @classmethod
    def validate_config(cls, config: Dict[str, Any]) -> Dict[str, Any]:
        return check_judge_settings(config, class_name=cls.__name__)

    @property
    def reads_trace(self) -> bool:
        """Whether the judge reads the unit's trace as numbered spans and cites them."""
        return self.judge_input == JudgeInput.TRACE

    @property
    def trace_text_limit(self) -> int:
        """The most characters of trace text, with the request and answer beside it."""
        return self.trace_text_max_chars or TRACE_TEXT_MAX_CHARS

    def _focus(self, text: Any) -> Any:
        """The request or answer of a judge reading the trace, cut so the two take at most
        half the limit: the trace already holds them."""
        if not isinstance(text, str):
            return text
        return cut_text(text, min(FIELD_MAX_CHARS, self.trace_text_limit // 4))[0]

    def _render_trace(self, trace: Trace, used: int = 0) -> TraceText:
        """The trace text within the limit, less the ``used`` characters of request and
        answer, so the setting bounds the whole prompt."""
        return render_trace(trace, self.trace_text_limit - used)

    @staticmethod
    def _trace_text_vars(trace: Trace, rendered: TraceText) -> Dict[str, Any]:
        """What the judge templates render for a judge reading the trace. The trace holds the
        context, metadata and tool calls, so their own sections are left out."""
        return {
            "context": trace.context,
            "metadata_text": None,
            "tool_calls_text": None,
            "trace_text": rendered.text,
            "span": unit_span(trace),
            "span_index": trace._span_index_base,
        }

    def _judge_vars(
        self, trace: Trace, input: Any, output: Any
    ) -> tuple[Any, Any, Dict[str, Any], Optional[TraceText]]:
        """The input and output to show, the template variables for ``trace``, and its text
        when the judge reads it."""
        if not self.reads_trace:
            return input, output, self._trace_template_vars(trace), None
        input, output = self._focus(input), self._focus(output)
        used = sum(len(text) for text in (input, output) if isinstance(text, str))
        rendered = self._render_trace(trace, used)
        return input, output, self._trace_text_vars(trace, rendered), rendered

    @staticmethod
    def _trace_template_vars(trace: Trace) -> Dict[str, Any]:
        """The trace's context, metadata and tool calls as the judge templates render them.

        A conversation's transcript already shows each turn's metadata and tool calls, so
        only its context is passed beside it.
        """
        if trace.is_conversation:
            return {
                "context": trace.context,
                "metadata_text": None,
                "tool_calls_text": None,
                "conversation_turns": len(trace._turn_roots()),
            }
        metadata, tool_calls = trace.metadata, trace.tool_calls
        return {
            "context": trace.context,
            "metadata_text": (
                metadata
                if isinstance(metadata, str)
                else json.dumps(metadata, indent=2, default=str)
                if metadata
                else None
            ),
            "tool_calls_text": json.dumps(tool_calls, indent=2) if tool_calls else None,
        }

    def _validate_evaluate_inputs(
        self,
        input: str,
        output: str,
        expected_output: Optional[str] = None,
        context: Optional[List[str]] = None,
    ) -> None:
        """
        Validate common inputs for evaluate method.

        Args:
            input (str): The input query/question
            output (str): The system output/response
            expected_output (Optional[str]): The expected or reference output
            context (Optional[List[str]]): List of context chunks

        Raises:
            ValueError: If any input validation fails
        """
        if not isinstance(input, str):
            raise ValueError("input must be a string")

        if not isinstance(output, str):
            raise ValueError(
                "output must be a string. For dict/list output, serialize with "
                "json.dumps() before passing to evaluate()."
            )

        if context is not None and not isinstance(context, list):
            raise ValueError("context must be a list of strings or None")

    def _nothing_to_judge(
        self, expected: Optional[str], context: Optional[List[str]]
    ) -> Optional[MetricResult]:
        """A not-applicable result when what the metric requires wasn't given, else None."""
        if self.requires_ground_truth and not (expected or "").strip():
            return rule_not_applicable(NO_EXPECTED_RESPONSE)
        if self.requires_context and not has_documents(context):
            return rule_not_applicable(NO_CONTEXT)
        return None

    def _get_base_details(self, prompt: str) -> Dict[str, Any]:
        """
        Get base details dictionary common to all metric types.

        Args:
            prompt (str): The evaluation prompt

        Returns:
            Dict[str, Any]: Base details dictionary
        """
        return get_base_details(self.score_type, prompt, metric_name=self.name)

    def _handle_evaluation_error(
        self, e: Exception, details: Dict[str, Any], default_score: Any
    ) -> MetricResult:
        """
        Handle evaluation errors with consistent logging and error details.

        Args:
            e (Exception): The exception that occurred
            details (Dict[str, Any]): Details dictionary to update
            default_score (Any): Default score to return on error

        Returns:
            MetricResult: Error result with default score
        """
        return handle_evaluation_error(e, self.name, self.model, details, default_score)

    def _setup_jinja_environment(self) -> None:
        """
        Set up Jinja environment for template rendering.

        This method initializes a Jinja2 environment with the templates directory
        and configures it for optimal template rendering performance.
        """
        templates_dir = Path(__file__).resolve().parent / "templates"
        self.jinja_env = setup_jinja_environment(templates_dir)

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

        This method renders the Jinja2 template with all necessary variables to create
        a comprehensive evaluation prompt for the LLM.

        Args:
            input (str): The input query/question
            output (str): The system output/response
            expected_output (str): The expected or reference output
            context (Optional[List[str]], optional): List of context chunks used for the response.
                Defaults to None.
            **additional_template_vars: Additional template variables specific to the metric type

        Returns:
            str: The rendered prompt template ready to be sent to the LLM

        Raises:
            ValueError: If context format is invalid
            ValueError: If template loading fails
            ValueError: If template rendering fails
        """
        try:
            context_text = "\n".join(context) if context else "No context provided."
        except (TypeError, AttributeError) as e:
            raise ValueError(f"Invalid context format: {e}") from e

        try:
            # Load the template
            template = self.jinja_env.get_template("prompt_metric.jinja")
        except Exception as e:
            raise ValueError(f"Failed to load template: {e}") from e

        if self.score_type is None:
            raise ValueError("score_type must be set before calling _get_prompt_template")

        # Prepare base template variables
        template_vars = {
            **self._filled(additional_template_vars.pop("goal_place", None)),
            "input": input,
            "context_text": context_text,
            "expected_output": expected_output,
            "output": output,
            "score_type": self.score_type.value,
        }

        # Add any additional template variables specific to the metric type
        template_vars.update(additional_template_vars)

        try:
            # Render the template with all required variables
            prompt = template.render(**template_vars)
        except Exception as e:
            raise ValueError(f"Failed to render template: {e}") from e

        return prompt
