"""Stored metric results, as a trace or a test result carries them.

The platform stores one row per metric it ran on a test result, a production turn or a
conversation (``ResultLevel.METRIC``, the combined verdict), and one row per span or turn a
per-span or per-turn metric judged (``ResultLevel.UNIT``). ``Trace.metric_results`` and
``TestResult.metric_results`` read them::

    for span_id, rows in trace.metric_results.failing().by_span().items():
        print(span_id, [row.metric for row in rows])

To count them across many traces or runs, use ``Insights(entity="metric_unit")``.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Dict, Iterable, List, Optional

from pydantic import AfterValidator, AliasChoices, BaseModel, ConfigDict, Field, model_validator


class ResultLevel(StrEnum):
    """A metric's combined verdict, or one unit (span or turn) it judged."""

    METRIC = "metric"
    UNIT = "unit"


class ResultSource(StrEnum):
    """Where a result came from: a test run, or production traces."""

    TEST = "test"
    TRACE = "trace"


class ResultVerdict(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NOT_APPLICABLE = "not_applicable"
    """Nothing to judge: no matching span, or a rule's data was not recorded."""
    INCONCLUSIVE = "inconclusive"
    """Judged, but without a verdict."""


def _verdict(passed: Optional[bool], not_applicable: bool) -> ResultVerdict:
    if not_applicable:
        return ResultVerdict.NOT_APPLICABLE
    if passed is None:
        return ResultVerdict.INCONCLUSIVE
    return ResultVerdict.PASS if passed else ResultVerdict.FAIL


class MetricResult(BaseModel):
    """One stored result. ``span_id`` is the judged span on a unit row; ``subject_span_id``
    the turn's root span on a production turn's rows."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    id: Optional[str] = None
    level: ResultLevel
    source: Optional[ResultSource] = None
    metric: str = Field(validation_alias=AliasChoices("metric", "metric_name"))
    metric_id: Optional[str] = None
    target: Optional[str] = None
    trace_id: Optional[str] = None
    span_id: Optional[str] = Field(
        default=None, validation_alias=AliasChoices("span_id", "unit_span_id")
    )
    subject_span_id: Optional[str] = None
    span_name: Optional[str] = None
    kind: Optional[str] = Field(default=None, validation_alias=AliasChoices("kind", "span_kind"))
    agent: Optional[str] = Field(default=None, validation_alias=AliasChoices("agent", "agent_name"))
    index: Optional[int] = Field(default=None, validation_alias=AliasChoices("index", "unit_index"))
    """A unit's place in the order its metric judged them."""
    passed: Optional[bool] = Field(
        default=None, validation_alias=AliasChoices("passed", "is_successful")
    )
    not_applicable: bool = False
    verdict: Optional[ResultVerdict] = None
    score: Optional[float] = None
    score_label: Optional[str] = None
    """A categorical score ("polite"), where ``score`` holds numbers only."""
    reason: Optional[str] = None
    measured: Any = None
    """What a rule measured, such as a duration in milliseconds."""
    expected: Any = None
    """What a rule held the measured value to."""
    has_override: bool = False
    test_result_id: Optional[str] = None
    test_run_id: Optional[str] = None
    environment: Optional[str] = None
    occurred_at: Optional[datetime] = None

    @model_validator(mode="after")
    def _fill_verdict(self) -> "MetricResult":
        if self.verdict is None:
            self.verdict = _verdict(self.passed, self.not_applicable)
        return self

    @property
    def turn(self) -> Optional[int]:
        """The turn a turn unit judged, 0 for the first; None for any other row."""
        from rhesis.sdk.metrics.targets import TargetKind

        if self.level is ResultLevel.UNIT and self.target == TargetKind.TURN.value:
            return self.index
        return None

    @property
    def failed(self) -> bool:
        return self.verdict is ResultVerdict.FAIL


class MetricResults(List[MetricResult]):
    """A list of stored results, with the cuts a script needs most."""

    def failing(self) -> "MetricResults":
        """The results that failed; not applicable and inconclusive ones are not failures."""
        return MetricResults(row for row in self if row.failed)

    def units(self) -> "MetricResults":
        """The rows of single spans and turns, without the metrics' combined verdicts."""
        return MetricResults(row for row in self if row.level is ResultLevel.UNIT)

    def by_span(self) -> Dict[str, "MetricResults"]:
        """Unit rows by the span they judged, in the order they come."""
        spans: Dict[str, MetricResults] = {}
        for row in self.units():
            if row.span_id:
                spans.setdefault(row.span_id, MetricResults()).append(row)
        return spans


def _as_results(rows: Iterable[MetricResult]) -> MetricResults:
    return rows if isinstance(rows, MetricResults) else MetricResults(rows)


#: A field holding stored results: a plain list in the API, ``MetricResults`` once read.
MetricResultsField = Annotated[List[MetricResult], AfterValidator(_as_results)]
