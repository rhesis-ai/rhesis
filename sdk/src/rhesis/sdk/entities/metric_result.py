"""Stored metric results, as a trace or a test result carries them.

The platform stores one row per metric it ran on a test result, a production turn or a
conversation (``ResultLevel.METRIC``, the combined verdict), and one row per span or turn a
per-span or per-turn metric judged (``ResultLevel.UNIT``). ``Trace.metric_results`` and
``TestResult.metric_results`` read them::

    for span_id, rows in trace.metric_results.failing().by_span().items():
        print(span_id, [row.metric_name for row in rows])

Fields carry the API's names. To count results across many traces or runs, use
``Insights(entity="metric_unit")``. Not to be confused with ``rhesis.sdk.metrics.MetricResult``,
what a metric returns when it runs.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Dict, Iterable, List, Optional, Type, TypeVar, Union

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, model_validator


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


E = TypeVar("E", bound=StrEnum)


def _known(enum: Type[E]):
    """A value of ``enum`` when it is one; a value a newer platform added stays its string,
    so one new value never fails reading the whole trace or result."""

    def read(value: Any) -> Any:
        try:
            return enum(value)
        except ValueError:
            return value

    return BeforeValidator(read)


Level = Annotated[Union[ResultLevel, str], _known(ResultLevel)]
Source = Annotated[Union[ResultSource, str], _known(ResultSource)]
Verdict = Annotated[Union[ResultVerdict, str], _known(ResultVerdict)]


def _verdict(is_successful: Optional[bool], not_applicable: bool) -> ResultVerdict:
    if not_applicable:
        return ResultVerdict.NOT_APPLICABLE
    if is_successful is None:
        return ResultVerdict.INCONCLUSIVE
    return ResultVerdict.PASS if is_successful else ResultVerdict.FAIL


class StoredMetricResult(BaseModel):
    """One stored result. ``unit_span_id`` is the judged span on a unit row;
    ``subject_span_id`` the turn's root span on a production turn's rows."""

    model_config = ConfigDict(extra="ignore")

    id: Optional[str] = None
    level: Level
    source: Optional[Source] = None
    metric_id: Optional[str] = None
    metric_name: str
    target: Optional[str] = None
    trace_id: Optional[str] = None
    subject_span_id: Optional[str] = None
    unit_span_id: Optional[str] = None
    unit_index: Optional[int] = None
    """A unit's place in the order its metric judged them; a turn unit's is its turn."""
    span_kind: Optional[str] = None
    span_name: Optional[str] = None
    agent_name: Optional[str] = None
    is_successful: Optional[bool] = None
    not_applicable: bool = False
    verdict: Optional[Verdict] = None
    """Computed from ``is_successful`` and ``not_applicable``, which win if the two disagree."""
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
    def _computed_verdict(self) -> "StoredMetricResult":
        self.verdict = _verdict(self.is_successful, self.not_applicable)
        return self

    @property
    def turn(self) -> Optional[int]:
        """The turn a turn unit judged, 0 for the first; None for any other row."""
        from rhesis.sdk.metrics.targets import TargetKind

        if self.level == ResultLevel.UNIT and self.target == TargetKind.TURN.value:
            return self.unit_index
        return None


class StoredMetricResults(List[StoredMetricResult]):
    """A list of stored results, with the cuts a script needs most. Slices and sums are
    ``StoredMetricResults`` too."""

    def __getitem__(self, index):
        found = super().__getitem__(index)
        return StoredMetricResults(found) if isinstance(index, slice) else found

    def __add__(self, other: Iterable[StoredMetricResult]) -> "StoredMetricResults":
        return StoredMetricResults([*self, *other])

    def failing(self) -> "StoredMetricResults":
        """The results that failed; not applicable and inconclusive ones are not failures."""
        return StoredMetricResults(row for row in self if row.verdict == ResultVerdict.FAIL)

    def units(self) -> "StoredMetricResults":
        """The rows of single spans and turns, without the metrics' combined verdicts."""
        return StoredMetricResults(row for row in self if row.level == ResultLevel.UNIT)

    def by_span(self) -> Dict[str, "StoredMetricResults"]:
        """Unit rows by the span they judged, in the order they come. Leaves out the
        metrics' combined rows, and units whose span has no id (a tool call reported in a
        response rather than traced)."""
        spans: Dict[str, StoredMetricResults] = {}
        for row in self.units():
            if row.unit_span_id:
                spans.setdefault(row.unit_span_id, StoredMetricResults()).append(row)
        return spans


def _as_results(rows: Iterable[StoredMetricResult]) -> StoredMetricResults:
    return rows if isinstance(rows, StoredMetricResults) else StoredMetricResults(rows)


#: A field holding stored results: a plain list in the API, ``StoredMetricResults`` once read.
StoredMetricResultsField = Annotated[List[StoredMetricResult], AfterValidator(_as_results)]

#: A trace's worst verdict per judged span id; a verdict a newer platform added stays text.
SpanVerdicts = Dict[str, Verdict]
