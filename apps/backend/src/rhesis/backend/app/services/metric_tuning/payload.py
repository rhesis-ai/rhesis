"""The case payload: what a tuning case shows its metric.

A tuning case puts the metric in the system-under-test role, so the case's
``test_parameters`` hold what that system receives -- the whole case being judged,
not just the question. Input, output and the case's reference answer travel
together. See domain.local/adr/0003.

Nothing a human wrote about the case is in here. There is no expected verdict any
more (ADR-0005), but the structural rule it protected still holds: a judgement and
its comment are written after the metric has spoken and must never enter the
invocation, or the scorecard measures the metric's ability to read a hint.

Parsing is total, the same contract as ``schemas/metric_tuning_metadata.py``:
a stored payload that will not parse comes back as an all-defaults payload
carrying the raw value as ``input``, so it still renders as something a human can
repair rather than vanishing or raising.
"""

import json
import logging
from typing import Any, Dict, List, Optional

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)


class CasePayload(BaseModel):
    """The situation a tuning case presents to its metric."""

    model_config = ConfigDict(extra="allow", validate_assignment=True, populate_by_name=True)

    # What was asked of the system under test.
    input: str = ""
    # The answer the metric has to judge.
    output: str = ""
    # What the system under test should have answered. Optional: plenty of
    # metrics judge an answer without a reference to compare it to.
    #
    # Read under its old name too. Cases written before ADR-0005 retired the word
    # "expected" from this field still have `expected_output` in their stored
    # payload, and a rename that dropped their reference answer would be a silent
    # edit to the thing being scored.
    reference_answer: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("reference_answer", "expected_output"),
    )


def case_turns(payload: CasePayload) -> List[Dict[str, str]]:
    """A case as test turns: its input given with the answer being judged, never sent."""
    if not payload.input.strip():
        return []
    return [{"input": payload.input.strip(), "reply": payload.output.strip()}]


def dump_payload(payload: CasePayload) -> Dict[str, Any]:
    """A payload as stored in the case's ``test_parameters``."""
    return payload.model_dump(mode="json", exclude_none=True, by_alias=False)


def parse_payload(raw: Any) -> CasePayload:
    """Parse a case's ``test_parameters``. Never raises -- see module docstring."""
    if not raw:
        return CasePayload()
    if not isinstance(raw, dict):
        return CasePayload(input=str(raw))
    try:
        return CasePayload.model_validate(raw)
    except ValidationError:
        logger.warning("Failed to parse tuning case payload %r; using defaults", raw)
        return CasePayload(input=json.dumps(raw))
