"""Asking a judge that reads the trace which spans its score rests on.

The trace reaches the judge as numbered spans (``rhesis.sdk.metrics.trace_text``), so it can
name the spans it based its score on. They're stored with the result, and the trace view
marks them. Asked for whenever a judge reads the trace, in place of ``relevant_turns``.
"""

import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.base import MetricResult
from rhesis.sdk.metrics.providers.native.base import JudgeBase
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


#: A span number as a judge may write it: 4, "4" or "[4]".
_SPAN_NUMBER = re.compile(r"^\s*\[?\s*(\d+)\s*\]?\s*$")


class SpanReferences(BaseModel):
    # Any items, so one badly written number can't fail the response and lose the score.
    relevant_spans: List[Any] = Field(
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


def _span_number(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    match = _SPAN_NUMBER.match(value) if isinstance(value, str) else None
    return int(match.group(1)) if match else None


def cited_spans(numbers: Any, rendered: TraceText) -> List[RelevantSpan]:
    """The spans ``numbers`` name, each once and in order. A number may be written 4, "4" or
    "[4]"; anything else, and a number not in the text (made up or misread), is dropped."""
    if not isinstance(numbers, list):
        return []
    shown = rendered.by_index()
    seen: List[int] = []
    for value in numbers:
        number = _span_number(value)
        if number in shown and number not in seen:
            seen.append(number)
    return [RelevantSpan(**shown[number].model_dump()) for number in seen]


def with_citations(result: MetricResult, rendered: TraceText, trace: Trace) -> MetricResult:
    """``result`` with the judge's span numbers as ``RelevantSpan`` rows. On a whole
    conversation, ``relevant_turns`` are the turns the cited spans sit in."""
    details: Dict[str, Any] = result.details
    if ResultKey.RELEVANT_SPANS not in details:
        return result
    cited = cited_spans(details[ResultKey.RELEVANT_SPANS], rendered)
    details[ResultKey.RELEVANT_SPANS] = [span.model_dump() for span in cited]
    if JudgeBase.cites_turns(trace):
        details[RELEVANT_TURNS_KEY] = turns_of(trace, [span.index for span in cited])
    return result
