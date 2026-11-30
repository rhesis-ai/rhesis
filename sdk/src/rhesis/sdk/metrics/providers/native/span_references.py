"""Asking a judge that reads the trace which spans its score rests on.

The trace reaches the judge as numbered spans (``rhesis.sdk.metrics.trace_text``), so it can
name the spans it based its score on. They're stored with the result, and the trace view
marks them. Asked for whenever a judge reads the trace, in place of ``relevant_turns``.
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.base import MetricResult
from rhesis.sdk.metrics.targets import ResultKey
from rhesis.sdk.metrics.trace_text import TraceText, turns_of

#: The key ``relevant_turns`` is stored under, which the drawer's "see turn N" links read.
RELEVANT_TURNS_KEY = "relevant_turns"

# Framed as a record of a score already chosen, like TURN_REFERENCE_INSTRUCTION: asking for
# "the spans that show the problem" can change the score.
SPAN_REFERENCE_INSTRUCTION = (
    "\n\nAfter you have chosen your score, also return `relevant_spans`: the numbers of the "
    'spans ("[1]", "[2]", ...) your score is based on. This is a record of your '
    "reasoning; it must not change the score."
)


class SpanReferences(BaseModel):
    relevant_spans: List[int] = Field(
        default_factory=list,
        description="Numbers of the spans the score rests on",
    )


class RelevantSpan(BaseModel):
    """One span a judge cited. A reported tool call has no span id, but still a number and a
    name to show."""

    index: int
    span_id: Optional[str] = None
    kind: str
    name: Optional[str] = None


def cited_spans(numbers: Any, rendered: TraceText) -> List[RelevantSpan]:
    """The spans ``numbers`` name, each once and in order. A number not in the text is
    dropped: the judge made it up or misread it."""
    if not isinstance(numbers, list):
        return []
    shown = rendered.by_index()
    seen: List[int] = []
    for number in numbers:
        if isinstance(number, int) and not isinstance(number, bool) and number in shown:
            if number not in seen:
                seen.append(number)
    return [RelevantSpan(**shown[number].model_dump()) for number in seen]


def with_citations(result: MetricResult, rendered: TraceText, trace: Trace) -> MetricResult:
    """``result`` with the judge's span numbers as ``RelevantSpan`` rows. On a conversation,
    ``relevant_turns`` are the turns the cited spans sit in."""
    details: Dict[str, Any] = result.details
    if ResultKey.RELEVANT_SPANS not in details:
        return result
    cited = cited_spans(details[ResultKey.RELEVANT_SPANS], rendered)
    details[ResultKey.RELEVANT_SPANS] = [span.model_dump() for span in cited]
    if trace.is_conversation:
        details[RELEVANT_TURNS_KEY] = turns_of(trace, [span.index for span in cited])
    return result
