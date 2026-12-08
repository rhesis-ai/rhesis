"""Stored metric results as the API returns them: on a trace's spans and on test results."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import UUID4, BaseModel, ConfigDict, ValidationError, computed_field, field_validator

from rhesis.backend.app.constants import CARRIED_FROM_KEY, ResultVerdict


def verdict_of(is_successful: Optional[bool], not_applicable: bool) -> ResultVerdict:
    if not_applicable:
        return ResultVerdict.NOT_APPLICABLE
    if is_successful is None:
        return ResultVerdict.INCONCLUSIVE
    return ResultVerdict.PASS if is_successful else ResultVerdict.FAIL


class RelevantSpanRead(BaseModel):
    """A span a judge reading the trace cited. A reported tool call has no span id."""

    index: int
    span_id: Optional[str] = None
    kind: Optional[str] = None
    name: Optional[str] = None


def valid_relevant_spans(value: Any) -> Optional[List[RelevantSpanRead]]:
    """The citations in ``value`` that read as spans; the rest are dropped, so one bad item
    stored by a client can't fail a read. None when none is left."""
    if not isinstance(value, list):
        return None
    kept = []
    for item in value:
        if isinstance(item, dict) and isinstance(item.get("index"), bool):
            continue
        try:
            kept.append(RelevantSpanRead.model_validate(item, strict=True))
        except ValidationError:
            continue
    return kept or None


class SpanCitation(BaseModel):
    """A stored result whose judge cited a span, for the trace view's marker."""

    metric_name: str
    metric_id: Optional[UUID4] = None
    source: str
    verdict: ResultVerdict


class MetricResultRead(BaseModel):
    """One stored result: a metric's combined verdict (``level`` metric) or one span or turn
    it judged (``level`` unit)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID4
    source: str
    level: str
    metric_id: Optional[UUID4] = None
    metric_name: str
    target: Optional[str] = None
    trace_id: Optional[str] = None
    subject_span_id: Optional[str] = None
    unit_span_id: Optional[str] = None
    unit_index: Optional[int] = None
    span_kind: Optional[str] = None
    span_name: Optional[str] = None
    agent_name: Optional[str] = None
    is_successful: Optional[bool] = None
    not_applicable: bool = False
    score: Optional[float] = None
    score_label: Optional[str] = None
    reason: Optional[str] = None
    measured: Optional[Any] = None
    expected: Optional[Any] = None
    relevant_spans: Optional[List[RelevantSpanRead]] = None
    has_override: bool = False
    automated_success: Optional[bool] = None
    #: A reviewer's change: ``original_value``, who and when, and ``carried_from`` (the row it
    #: was copied from) when a re-score carried it.
    override: Optional[Dict[str, Any]] = None
    test_result_id: Optional[UUID4] = None
    test_run_id: Optional[UUID4] = None
    environment: Optional[str] = None
    occurred_at: datetime

    @field_validator("relevant_spans", mode="before")
    @classmethod
    def _tolerate_bad_citations(cls, value: Any) -> Optional[List[RelevantSpanRead]]:
        return valid_relevant_spans(value)

    @computed_field
    @property
    def override_disagrees(self) -> bool:
        """A reviewer's verdict a re-score carried here, which its own judge didn't reach."""
        carried = bool(self.override and self.override.get(CARRIED_FROM_KEY))
        verdicts = (self.automated_success, self.is_successful)
        # An inconclusive judge reached no verdict to disagree with.
        return carried and None not in verdicts and verdicts[0] != verdicts[1]

    @computed_field
    @property
    def verdict(self) -> ResultVerdict:
        """pass, fail, not_applicable or inconclusive."""
        return verdict_of(self.is_successful, self.not_applicable)
