"""How a categorical judge gets a category out of its model, one scorer per model kind.

A text LLM is prompted and asked for ``{score, reason}`` JSON. A decision model
(Jev) is asked one ``choice`` question over the categories. Supporting another
model kind means adding a scorer here and listing it in ``_SCORERS``.
"""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Literal, Optional

from pydantic import create_model

from rhesis.sdk.metrics.constants import JUDGE_TEMPERATURE
from rhesis.sdk.metrics.providers.native.span_references import (
    SPAN_REFERENCE_INSTRUCTION,
    SpanReferences,
)
from rhesis.sdk.metrics.providers.native.turn_references import (
    TURN_REFERENCE_INSTRUCTION,
    TurnReferences,
)
from rhesis.sdk.models.base import BaseDecisionModel, BaseLLM

if TYPE_CHECKING:
    from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge


@dataclass(frozen=True)
class Evidence:
    """What the judge was handed to evaluate."""

    input: str
    output: str
    expected_output: str
    context: List[str]
    metadata_text: Optional[str] = None
    tool_calls_text: Optional[str] = None
    # ``output`` is a numbered multi-turn transcript, so ask which turns the verdict rests on.
    cite_turns: bool = False
    # The unit's trace as numbered spans, for a judge reading the trace; it cites spans.
    trace_text: Optional[str] = None
    span: Optional[Dict[str, Any]] = None
    # The expected values the judge names, besides the expected response.
    expected_text: Optional[str] = None
    # Where the prompt already has the goal, when ``input`` is one.
    goal_place: Optional[str] = None


@dataclass(frozen=True)
class Request:
    """A prepared request: ``prompt`` is recorded in the result, ``payload`` is sent."""

    prompt: str
    payload: Any
    cite_turns: bool = False
    cite_spans: bool = False


@dataclass(frozen=True)
class Verdict:
    score: str
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)


class CategoricalScorer(ABC):
    def __init__(self, judge: "CategoricalJudge"):
        self.judge = judge

    @abstractmethod
    def prepare(self, evidence: Evidence) -> Request:
        """Build the request. Raises ValueError when the evidence can't be rendered."""

    @abstractmethod
    async def a_score(self, request: Request) -> Verdict:
        """Send the request and read the chosen category back."""


class TextCategoricalScorer(CategoricalScorer):
    def prepare(self, evidence: Evidence) -> Request:
        prompt = self.judge._get_prompt_template(
            evidence.input,
            evidence.output,
            evidence.expected_output,
            evidence.context,
            metadata_text=evidence.metadata_text,
            tool_calls_text=evidence.tool_calls_text,
            trace_text=evidence.trace_text,
            span=evidence.span,
            expected_text=evidence.expected_text,
            goal_place=evidence.goal_place,
        )
        cite_spans = evidence.trace_text is not None
        if cite_spans:
            prompt += SPAN_REFERENCE_INSTRUCTION
        elif evidence.cite_turns:
            prompt += TURN_REFERENCE_INSTRUCTION
        return Request(
            prompt=prompt, payload=prompt, cite_turns=evidence.cite_turns, cite_spans=cite_spans
        )

    async def a_score(self, request: Request) -> Verdict:
        categories = self.judge.categories
        score_literal = (
            Literal[tuple(categories)] if len(categories) > 1 else Literal[categories[0]]
        )
        references = SpanReferences if request.cite_spans else TurnReferences
        schema = create_model(
            "ScoreResponseCategorical",
            __base__=references if request.cite_spans or request.cite_turns else None,
            score=(score_literal, ...),
            reason=(str, ...),
        )
        response = await self.judge.model.a_generate(
            request.payload, schema=schema, temperature=JUDGE_TEMPERATURE
        )
        parsed = schema(**response)  # type: ignore[arg-type]
        details = parsed.model_dump(exclude={"score", "reason"})
        return Verdict(score=parsed.score, reason=parsed.reason, details=details)  # type: ignore[attr-defined]


class DecisionCategoricalScorer(CategoricalScorer):
    """The evidence goes in as ``state`` and the metric's criteria as the question."""

    QUESTION_ID = "score"

    def prepare(self, evidence: Evidence) -> Request:
        optional = {
            "context": "\n".join(evidence.context) if evidence.context else None,
            "metadata": evidence.metadata_text,
            "tool_calls": evidence.tool_calls_text,
            "trace": evidence.trace_text,
            "expected_output": evidence.expected_output,
            "expected": evidence.expected_text,
        }
        # Input and output are always sent: an empty reply is evidence, not a missing field.
        state = {
            "input": evidence.input,
            **{k: v for k, v in optional.items() if v},
            "output_to_evaluate": evidence.output,
        }
        judge = self.judge
        goal = 'the "input", which is the goal' if evidence.goal_place else None
        instructions = "\n\n".join(part for part in judge._filled(goal).values() if part)
        # Categories have no descriptions of their own, so the name stands in for one.
        question = {
            "type": "choice",
            "instructions": instructions,
            "criteria": {category: category for category in judge.categories},
        }
        prompt = json.dumps({"state": state, "question": question}, indent=2)
        return Request(prompt=prompt, payload=(state, {self.QUESTION_ID: question}))

    async def a_score(self, request: Request) -> Verdict:
        """Score the request, rejecting choices outside the judge's categories."""
        state, questions = request.payload
        answers = await self.judge.model.a_decide(state, questions)
        answer = answers[self.QUESTION_ID]
        score = answer["choice"]
        categories = list(questions[self.QUESTION_ID]["criteria"])
        if score not in categories:
            raise ValueError(
                f"Expected decision model to choose one of {categories!r}, got {score!r}"
            )
        probabilities = answer.get("probabilities") or {}
        probability = probabilities.get(score)
        # Decision models give no reasoning; the probability is the explanation there is.
        reason = f"Chose '{score}'" + (
            f" (p={probability:.2f})." if probability is not None else "."
        )
        return Verdict(
            score=score,
            reason=reason,
            details={"probabilities": probabilities, "confidence": answer.get("confidence")},
        )


_SCORERS = (
    (BaseDecisionModel, DecisionCategoricalScorer),
    (BaseLLM, TextCategoricalScorer),
)


def scorer_for(judge: "CategoricalJudge") -> CategoricalScorer:
    for model_type, scorer in _SCORERS:
        if isinstance(judge.model, model_type):
            return scorer(judge)
    raise TypeError(f"No categorical scorer for {type(judge.model).__name__}")
