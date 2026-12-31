"""A judge of the path an agent took: for when several paths are acceptable.

The ``ToolCallTrajectory`` rule passes only when the calls line up with the expected ones in a
fixed way. ``TrajectoryJudge`` reads the unit's trace and scores the path from 0 to 1, against
the expected tool calls when the unit has them and against its written criteria otherwise.
"""

import json
from enum import StrEnum
from typing import Any, ClassVar, Dict, List, Optional, Tuple, Union

from rhesis.sdk.async_utils import run_sync
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.arguments import evaluation_arguments
from rhesis.sdk.metrics.base import MetricResult, MetricType
from rhesis.sdk.metrics.expectations import Expectations, ExpectationsLike, ExpectedToolCall
from rhesis.sdk.metrics.providers.native.configs import (
    JUDGE_INPUT_KEY,
    JudgeInput,
    check_judge_settings,
)
from rhesis.sdk.metrics.providers.native.numeric_judge import (
    NumericJudge,
    NumericSpanScoreResponse,
)
from rhesis.sdk.metrics.providers.native.rules import rule_not_applicable
from rhesis.sdk.metrics.providers.native.span_references import (
    SPAN_REFERENCE_INSTRUCTION,
    with_citations,
)
from rhesis.sdk.metrics.targets import TARGETS, TargetKind
from rhesis.sdk.metrics.trace_text import numbered_spans, unit_span
from rhesis.sdk.metrics.utils import set_explanation
from rhesis.sdk.models.base import BaseLLM
from rhesis.telemetry.attributes import AIAttributes

#: A path passes at this score or more.
DEFAULT_TRAJECTORY_THRESHOLD = 0.7
DEFAULT_TRAJECTORY_CRITERIA = (
    "The system takes a sound path to the request's goal: it calls the tools and agents the "
    "task needs, with correct arguments, in an order that makes sense, without steps that "
    "repeat work for no reason or take an action the request did not ask for."
)
_TEMPLATE = "trajectory_judge.jinja"

#: The detail that says what the path was compared with.
COMPARED_WITH_KEY = "compared_with"


class ComparedWith(StrEnum):
    """What the Trajectory Judge held the path to."""

    EXPECTED_TOOL_CALLS = "expected_tool_calls"
    CRITERIA = "criteria"


#: The steps a path is made of; a unit with none of them below its root has no path.
_STEP_KINDS = frozenset(
    {
        AIAttributes.OPERATION_TOOL_INVOKE,
        AIAttributes.OPERATION_RETRIEVAL,
        AIAttributes.OPERATION_LLM_INVOKE,
        AIAttributes.OPERATION_AGENT_INVOKE,
    }
)


class TrajectoryJudge(NumericJudge):
    """Score the path an agent took through a unit's trace, from 0.0 to 1.0, passing at 0.7.

    It always reads the trace, and cites the spans its score rests on. It compares the steps
    with the expected tool calls when the unit has them, and with ``evaluation_prompt``
    otherwise. It takes the whole run (the default), the conversation, each turn and each
    agent; a single step has no path, so it takes no per-step target.

        TrajectoryJudge().evaluate(trace=trace, expectations={"tool_calls": [...]})
    """

    #: It already gets the expected tool calls.
    TAKES_NAMES: ClassVar[bool] = False

    SUPPORTED_TARGETS: ClassVar[Tuple[TargetKind, ...]] = (
        TargetKind.RUN,
        TargetKind.CONVERSATION,
        TargetKind.TURN,
        TargetKind.AGENT,
    )

    def __init__(
        self,
        evaluation_prompt: Optional[str] = None,
        evaluation_steps: Optional[str] = None,
        reasoning: Optional[str] = None,
        evaluation_examples: Optional[str] = None,
        threshold: Optional[float] = None,
        name: Optional[str] = None,
        description: Optional[str] = None,
        target: Optional[Union[str, Dict[str, Any]]] = None,
        model: Optional[Union[str, BaseLLM]] = None,
        id: Optional[str] = None,
        trace_text_max_chars: Optional[int] = None,
        **kwargs: Any,
    ):
        """
        Args:
            evaluation_prompt: What a sound path is, used when the unit has no expected tool
                calls. Defaults to a general description.
            threshold: The score a path needs to pass. Defaults to 0.7.
            target: What it judges: "run" (the default), "conversation", "turn" or "agent".
            trace_text_max_chars: The most characters of trace text, from 1,000 to 200,000.
        """
        check_judge_settings(kwargs, class_name=self.__class__.__name__)
        if kwargs.get(JUDGE_INPUT_KEY) == JudgeInput.INPUT_OUTPUT:
            raise ValueError("TrajectoryJudge always reads the trace; judge_input is 'trace'.")
        super().__init__(
            evaluation_prompt=evaluation_prompt or DEFAULT_TRAJECTORY_CRITERIA,
            evaluation_steps=evaluation_steps,
            reasoning=reasoning,
            evaluation_examples=evaluation_examples,
            min_score=0.0,
            max_score=1.0,
            threshold=DEFAULT_TRAJECTORY_THRESHOLD if threshold is None else threshold,
            name=name or "Trajectory Judge",
            description=description,
            metric_type=MetricType.CUSTOM_PROMPT,
            target=target,
            model=model,
            id=id,
            judge_input=JudgeInput.TRACE,
            trace_text_max_chars=trace_text_max_chars,
        )

    @classmethod
    def validate_config(cls, config: Dict[str, Any]) -> Dict[str, Any]:
        if config.get(JUDGE_INPUT_KEY) == JudgeInput.INPUT_OUTPUT:
            raise ValueError("TrajectoryJudge always reads the trace; judge_input is 'trace'.")
        return check_judge_settings(config, class_name=cls.__name__)

    @evaluation_arguments
    def evaluate(
        self, trace: Optional[Trace] = None, expectations: ExpectationsLike = None
    ) -> MetricResult:
        return run_sync(self.a_evaluate(trace=trace, expectations=expectations))

    @evaluation_arguments
    async def a_evaluate(
        self, trace: Optional[Trace] = None, expectations: ExpectationsLike = None
    ) -> MetricResult:
        """Score the path in ``trace``; not applicable when it has no step below its root.

        Returns the score, the reason and ``relevant_spans``, the steps the score rests on.
        """
        if not _has_steps(trace):
            return rule_not_applicable(
                "No tool calls, retrievals, model calls or agent runs were recorded, so there "
                f"is no path to judge. {TARGETS[TargetKind.TOOL_CALL].hint}"
            )
        request = self._focus(_request(trace))
        rendered = self._render_trace(trace, len(request or ""))
        expected = _expected_text(expectations)
        prompt = self.jinja_env.get_template(_TEMPLATE).render(
            evaluation_prompt=self.evaluation_prompt,
            evaluation_steps=self.evaluation_steps,
            reasoning=self.reasoning,
            evaluation_examples=self.evaluation_examples,
            expected_tool_calls=expected,
            input=request,
            span=unit_span(trace),
            trace_text=rendered.text,
            min_score=self.min_score,
            max_score=self.max_score,
        )
        result = await self._a_execute_numeric_evaluation(
            prompt=prompt + SPAN_REFERENCE_INSTRUCTION,
            response_schema=NumericSpanScoreResponse,
            additional_details={
                COMPARED_WITH_KEY: (
                    ComparedWith.EXPECTED_TOOL_CALLS if expected else ComparedWith.CRITERIA
                ).value
            },
        )
        return with_citations(result, rendered, trace)

    @classmethod
    def from_dict(cls, config: Dict[str, Any]) -> "TrajectoryJudge":
        keys = (
            "evaluation_prompt",
            "evaluation_steps",
            "reasoning",
            "evaluation_examples",
            "threshold",
            "name",
            "description",
            "target",
            "id",
            "trace_text_max_chars",
        )
        judge = cls(**{key: config[key] for key in keys if key in config})
        set_explanation(judge, config.get("explanation"))
        return judge


def _has_steps(trace: Optional[Trace]) -> bool:
    if trace is None:
        return False
    return any(not n.is_root and n.span.kind in _STEP_KINDS for n in numbered_spans(trace))


def _request(trace: Trace) -> Optional[str]:
    value = trace.input
    if value in (None, ""):
        return None
    return value if isinstance(value, str) else json.dumps(value, default=str)


def _calls(calls: List[ExpectedToolCall]) -> List[Dict[str, Any]]:
    return [call.model_dump(exclude_none=True) for call in calls]


def _expected_text(expectations: Optional[Expectations]) -> Optional[str]:
    """The expected tool calls as the template shows them: one list, or one per turn."""
    if expectations is None:
        return None
    if expectations.tool_calls is not None:
        return json.dumps(_calls(expectations.tool_calls), indent=2, default=str)
    per_turn = [turn.tool_calls for turn in expectations.replies or ()]
    if not any(calls is not None for calls in per_turn):
        return None
    turns = {
        f"turn {turn}": _calls(calls) if calls is not None else "any"
        for turn, calls in enumerate(per_turn, start=1)
    }
    return json.dumps(turns, indent=2, default=str)
