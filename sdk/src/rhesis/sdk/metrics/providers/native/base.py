from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, TypeVar, Union

from rhesis.sdk.entities.trace import Trace, TraceTurn
from rhesis.sdk.metrics.arguments import expected_responses, judged_turns, render_turns
from rhesis.sdk.metrics.base import BaseMetric, MetricResult
from rhesis.sdk.metrics.expectations import Expectations
from rhesis.sdk.metrics.mentions import (
    BEFORE_MAX_CHARS,
    Mention,
    before_text,
    compares_with_test,
    fill,
    mentions,
    missing,
    sections,
)
from rhesis.sdk.metrics.metric_input import MENTIONING_TEXT
from rhesis.sdk.metrics.providers.native.configs import (
    BaseJudgeConfig,
    JudgeInput,
    check_judge_settings,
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

#: The fewest characters of a turn's input or reply a judge reading the trace keeps.
MIN_TURN_FIELD_CHARS = 100

#: Put around the messages before a judged turn. Without the last sentence a judge could count
#: an earlier mistake against the turn.
_BEFORE = (
    "Messages before the turn to judge. They are here so you can understand it. Judge only the "
    "turn below: what is wrong in these messages does not count.\n\n{}\n\nThe turn to judge\n\n"
)


class JudgeBase(BaseMetric, SerializationMixin, BackendSyncMixin):
    """
    A generic metric that evaluates outputs based on a custom prompt template.
    Uses LLM to perform evaluation based on provided evaluation criteria.
    """

    MODEL_CALLS_PER_UNIT: ClassVar[Optional[int]] = 1
    #: Whether its question can ask for ``{{ expected.response }}`` and the like.
    TAKES_NAMES: ClassVar[bool] = True

    def __init__(self, config: BaseJudgeConfig, model: Optional[Union[BaseLLM, str]] = None):
        self.config = config
        super().__init__(config=self.config, model=model)
        self.evaluation_prompt = self.config.evaluation_prompt
        self.evaluation_steps = self.config.evaluation_steps
        self.reasoning = self.config.reasoning
        self.evaluation_examples = self.config.evaluation_examples
        self.judge_input = JudgeInput(self.config.judge_input)
        self.trace_text_max_chars = self.config.trace_text_max_chars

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

    @property
    def _focus_limit(self) -> int:
        return min(FIELD_MAX_CHARS, self.trace_text_limit // 4)

    def _focus(self, text: Any) -> Any:
        """The goal of a judge reading the trace, cut so it and the turns take about half the
        limit: the trace already holds them."""
        if not isinstance(text, str):
            return text
        return cut_text(text, self._focus_limit)[0]

    def _focus_turns(self, turns: List[TraceTurn]) -> List[TraceTurn]:
        """Each turn's input and reply cut to its share of the room, so every turn and its
        expected response stay whole in what the judge reads."""
        share = max(self._focus_limit // (2 * max(len(turns), 1)), MIN_TURN_FIELD_CHARS)
        return [
            turn.model_copy(
                update={
                    "input": cut_text(turn.input, share)[0],
                    "reply": None if turn.reply is None else cut_text(turn.reply, share)[0],
                }
            )
            for turn in turns
        ]

    def _render_trace(self, trace: Trace, used: int = 0) -> TraceText:
        """The trace text within the limit, less the ``used`` characters of goal and
        conversation, so the setting bounds the whole prompt."""
        return render_trace(trace, self.trace_text_limit - used)

    def _judge_vars(
        self,
        trace: Trace,
        input: Any,
        output: Any,
        expectations: Optional[Expectations],
    ) -> tuple[str, str, Dict[str, Any], Optional[TraceText]]:
        """What the judge reads, once checked against the metric's needs: the goal, if any,
        and the unit as a conversation of one or more turns, each with its expected response;
        the template variables; and the trace text when the judge reads the trace.

        A judge reading the trace sees each turn's context, metadata and tool calls there, so
        the turns leave them out."""
        turns = judged_turns(trace, input, output)
        expected = expected_responses(turns, expectations)
        goal = (expectations.goal if expectations else None) or ""
        given = next((response for response in expected if response is not None), None)
        asked = self.mentions
        if compares_with_test(asked):
            # It says what it compares with, so nothing else the test expects is given.
            goal, expected = "", [None] * len(turns)
            if self.requires_ground_truth and Mention.EXPECTED not in asked:
                asked = list(dict.fromkeys([*asked, Mention.EXPECTED_RESPONSE]))
        after = sections(asked, trace, expectations)
        template_vars: Dict[str, Any] = {"conversation_turns": len(turns)}
        if not self.reads_trace:
            conversation = self._between(trace, render_turns(turns, expected), after)
            self._validate_evaluate_inputs(goal, conversation, given, trace.context)
            return goal, conversation, template_vars, None
        goal = self._focus(goal)
        conversation = self._between(
            trace, render_turns(self._focus_turns(turns), expected, details=False), after
        )
        self._validate_evaluate_inputs(goal, conversation, given, trace.context)
        rendered = self._render_trace(trace, len(goal) + len(conversation))
        template_vars.update(
            trace_text=rendered.text, span=unit_span(trace), span_index=trace._span_index_base
        )
        return goal, conversation, template_vars, rendered

    @property
    def mentions(self) -> List[Mention]:
        """What the metric's texts ask for, written ``{{ expected }}``."""
        if not self.TAKES_NAMES:
            return []
        return mentions(*(getattr(self, key) for key in MENTIONING_TEXT))

    def _missing(
        self, trace: Trace, expectations: Optional[Expectations]
    ) -> Optional[MetricResult]:
        """The not-applicable result when something the metric asks for isn't there."""
        from rhesis.sdk.metrics.providers.native.rules import rule_not_applicable

        reason = missing(self.mentions, trace, expectations)
        return rule_not_applicable(reason) if reason else None

    def _between(self, trace: Trace, judged: str, after: str) -> str:
        """What is judged, between the messages before it and what the metric asks for. Only
        a turn gets the messages unasked."""
        if trace._turns_before and trace._turn_around is None:
            limit = min(BEFORE_MAX_CHARS, self.trace_text_limit // 4)
            judged = _BEFORE.format(before_text(trace._turns_before, limit)) + judged
        return f"{judged}\n\n{after}" if after else judged

    @staticmethod
    def cites_turns(trace: Trace) -> bool:
        """Whether the judge is asked which turns its score rests on: on a whole conversation,
        not on one turn or span a target picked."""
        return not trace._is_unit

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

        if expected_output is None and self.requires_ground_truth is True:
            raise ValueError(f"{self.name} metric requires ground truth but none was provided")

        if (context is None or len(context) == 0) and self.requires_context is True:
            raise ValueError(
                f"{self.name} metric requires context to evaluate. No context was provided."
            )

        if context is not None and not isinstance(context, list):
            raise ValueError("context must be a list of strings or None")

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

    def _get_prompt_template(self, input: str, output: str, **additional_template_vars) -> str:
        """The prompt sent to the LLM: ``input`` is the goal, ``output`` the conversation, and
        ``additional_template_vars`` the metric type's own variables and ``conversation_turns``.

        Raises:
            ValueError: If the template fails to load or render
        """
        try:
            # Load the template
            template = self.jinja_env.get_template("prompt_metric.jinja")
        except Exception as e:
            raise ValueError(f"Failed to load template: {e}") from e

        if self.score_type is None:
            raise ValueError("score_type must be set before calling _get_prompt_template")

        # Prepare base template variables
        template_vars = {
            **{key: fill(getattr(self, key)) for key in MENTIONING_TEXT},
            "input": input,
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
