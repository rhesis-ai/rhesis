"""Backend telemetry schemas - imports from SDK."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import UUID4, BaseModel, ConfigDict, Field, model_serializer, model_validator

from rhesis.backend.app.constants import ResultVerdict, SpanType
from rhesis.backend.app.schemas.metric_result import MetricResultRead, SpanCitation
from rhesis.backend.app.schemas.test_set import ExecutionMetric

# Import canonical schemas from SDK (source of truth)
from rhesis.telemetry.schemas import (
    AILLMAttributes,
    AIOperationType,
    AIToolAttributes,
    OTELSpan,
    OTELTraceBatch,
    SpanEvent,
    SpanKind,
    SpanLink,
    StatusCode,
    TraceIngestResponse,
)

from .comment import Comment
from .endpoint import Endpoint
from .project import Project
from .tag import TagRead
from .test import Test
from .test_result import TestResult
from .test_run import TestRun


class ExpectedToolCall(BaseModel):
    """A tool call a test expects. Mirrors the SDK's ``ExpectedToolCall``, which core
    installs don't have."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    arguments: Optional[Dict[str, Any]] = None


class TraceSource(str, Enum):
    """Filter traces by their source/origin."""

    ALL = "all"  # All traces
    TEST = "test"  # Only test execution traces (with test_run_id)
    OPERATION = "operation"  # Only normal operation traces (without test_run_id)


class TraceType(str, Enum):
    """Filter traces by single-turn vs multi-turn (conversation)."""

    ALL = "all"
    SINGLE_TURN = "Single-Turn"  # Traces without conversation_id
    MULTI_TURN = "Multi-Turn"  # Traces with conversation_id

    @classmethod
    def _missing_(cls, value: object):
        """Accept legacy snake_case query values during the canonical migration."""
        if not isinstance(value, str):
            return None
        return {
            "single_turn": cls.SINGLE_TURN,
            "multi_turn": cls.MULTI_TURN,
        }.get(value)


# Re-export SDK schemas for backward compatibility
__all__ = [
    "SpanKind",
    "StatusCode",
    "AIOperationType",
    "SpanEvent",
    "SpanLink",
    "AILLMAttributes",
    "AIToolAttributes",
    "OTELSpan",
    "OTELTraceBatch",
    "TraceIngestResponse",
    "TraceSummary",
    "TraceListResponse",
    "SpanNode",
    "TraceDetailResponse",
    "TraceMetricsResponse",
    "TraceSource",
    "TraceType",
    "SpanFilters",
    "SpanSummary",
    "SpanListResponse",
    "SpanFacetValue",
    "SpanFacetsResponse",
]

# Alias for consistency with existing backend code
OTELSpanCreate = OTELSpan


# Legacy alias (deprecated - use TraceIngestResponse)
TraceResponse = TraceIngestResponse


# Query response schemas
class TraceSummary(BaseModel):
    """Summary of a trace for list view."""

    trace_id: str
    project_id: str
    environment: str
    conversation_id: Optional[str] = None
    conversation_input: Optional[str] = Field(
        default=None,
        description="Input message for the (root) turn, sourced from the "
        "`rhesis.conversation.input` span attribute when present.",
    )
    start_time: datetime
    duration_ms: float
    span_count: int
    root_operation: str
    agent_name: Optional[str] = Field(
        default=None,
        description="Agent the trace's root span ran (`ai.agent.name`), when it is an agent run.",
    )
    status_code: str
    total_tokens: Optional[int] = None
    total_input_tokens: Optional[int] = None
    total_output_tokens: Optional[int] = None
    total_cost_usd: Optional[float] = None
    total_cost_eur: Optional[float] = None
    total_input_cost_usd: Optional[float] = None
    total_output_cost_usd: Optional[float] = None
    models: List[str] = Field(
        default_factory=list,
        description="Distinct models priced for this trace. Empty means nothing was "
        "priced, which is how a caller tells that apart from a trace that cost nothing.",
    )
    providers: List[str] = Field(
        default_factory=list,
        description="Distinct providers behind those models, 'unknown' where neither the "
        "span nor the model name placed one",
    )
    has_errors: bool

    # Test execution context (optional - only present for test execution traces)
    test_run_id: Optional[str] = Field(
        default=None, description="Test run ID if this trace is from a test execution"
    )
    test_result_id: Optional[str] = Field(
        default=None, description="Test result ID if this trace is from a test execution"
    )
    test_id: Optional[str] = Field(
        default=None, description="Test ID if this trace is from a test execution"
    )

    # Endpoint information (optional - only present for test execution traces)
    endpoint_id: Optional[str] = Field(
        default=None, description="Endpoint ID if this trace is linked to an endpoint"
    )
    endpoint_name: Optional[str] = Field(
        default=None, description="Endpoint name if this trace is linked to an endpoint"
    )

    # Trace metrics evaluation outcome. execution/verdict are the source of
    # truth (see app/outcomes.py); trace_metrics_status is the legacy
    # display name kept alongside them.
    trace_metrics_status: Optional[str] = Field(
        default=None, description="Evaluation status name (Pass/Fail/Error/Inconclusive)"
    )
    execution: str = Field(
        default="not_run",
        description=(
            "not_run | running | ok | error | cancelled -- "
            "did evaluation produce a usable observation"
        ),
    )
    verdict: Optional[str] = Field(
        default=None,
        description="pass | fail | inconclusive -- set only when execution == 'ok'",
    )

    conversation_quiet_until: Optional[datetime] = Field(
        default=None,
        description=(
            "When the conversation's metrics run, while they wait for it to go quiet; "
            "null otherwise"
        ),
    )

    # Human annotations
    has_annotations: Optional[bool] = Field(
        default=False, description="Whether this trace has human annotations"
    )
    last_annotation: Optional[Dict[str, Any]] = Field(
        default=None, description="Most recent trace-level annotation"
    )
    matches_annotation: bool = Field(
        default=False,
        description="Whether automated status matches the human annotation",
    )

    # Tags and comments count for summary view
    tags_count: Optional[int] = Field(
        default=0, description="Number of tags associated with this trace"
    )
    comments_count: Optional[int] = Field(
        default=0, description="Number of comments associated with this trace"
    )

    model_config = ConfigDict(from_attributes=True)


class TraceListResponse(BaseModel):
    """Response for list traces endpoint."""

    traces: List[TraceSummary]
    total: int = Field(..., description="Total traces matching filters")
    limit: int = Field(..., description="Results per page")
    offset: int = Field(..., description="Pagination offset")


@dataclass(frozen=True)
class SpanFilters:
    """Filters for the spans list and its facets.

    Test ids, trace_source and trace_type describe the trace, not the span: the test
    ids sit on root spans only, so they match every span of a trace whose root has them.
    """

    span_types: Optional[List[str]] = None
    span_names: Optional[List[str]] = None
    search: Optional[str] = None
    is_root: Optional[bool] = None
    status_code: Optional[str] = None
    environment: Optional[str] = None
    start_time_after: Optional[datetime] = None
    start_time_before: Optional[datetime] = None
    duration_min_ms: Optional[float] = None
    duration_max_ms: Optional[float] = None
    test_run_id: Optional[str] = None
    test_result_id: Optional[str] = None
    test_id: Optional[str] = None
    trace_type: TraceType = TraceType.ALL
    trace_source: TraceSource = TraceSource.ALL
    models: Optional[List[str]] = None
    providers: Optional[List[str]] = None
    agents: Optional[List[str]] = None
    tools: Optional[List[str]] = None
    # The SDK's Target: only the spans it picks, the root span of each of its units.
    target: Optional[Any] = None


class SpanSummary(BaseModel):
    """One span for the spans list."""

    id: str
    span_id: str
    trace_id: str
    parent_span_id: Optional[str] = None
    is_root: bool
    project_id: str
    span_name: str
    span_type: str
    name: Optional[str] = Field(
        default=None, description="The tool, agent or model the span names, if any"
    )
    trace_name: Optional[str] = Field(
        default=None, description="Name of the trace's first root span"
    )
    start_time: datetime
    duration_ms: float
    reported: bool = Field(
        default=False,
        description="Built from what a response reported: its duration is not a measurement",
    )
    status_code: str
    environment: str
    conversation_id: Optional[str] = None
    test_run_id: Optional[str] = None
    test_result_id: Optional[str] = None
    test_id: Optional[str] = None
    model: Optional[str] = None
    provider: Optional[str] = Field(
        default=None, description="Set only when the span names a model"
    )
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = Field(
        default=None, description="Null when the span reported no tokens at all"
    )
    cost_usd: Optional[float] = Field(
        default=None,
        description="Null when enrichment has not priced this span; only LLM calls are priced",
    )


class SpanListResponse(BaseModel):
    """Response for the list spans endpoint."""

    spans: List[SpanSummary]
    total: int = Field(..., description="Total spans matching filters")
    limit: int = Field(..., description="Results per page")
    offset: int = Field(..., description="Pagination offset")


class SpanFacetValue(BaseModel):
    value: str
    count: int


class SpanFacetsResponse(BaseModel):
    """Values the span filters can take, with counts. Each facet ignores its own filter."""

    span_types: List[SpanFacetValue]
    span_names: List[SpanFacetValue]
    span_names_truncated: bool = Field(
        default=False, description="More names exist than name_limit returned"
    )
    models: List[SpanFacetValue]
    agents: List[SpanFacetValue] = Field(default_factory=list)


class AttributeValueType(str, Enum):
    """An attribute's JSON type, as ``jsonb_typeof`` names it; ``mixed`` when spans differ."""

    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"
    ARRAY = "array"
    OBJECT = "object"
    NULL = "null"
    MIXED = "mixed"


class AttributeValueCount(BaseModel):
    value: str = Field(..., description="The value as text; cut when long")
    count: int
    truncated: bool = Field(default=False, description="The value was cut to fit")


class SpanAttributeSummary(BaseModel):
    """One attribute key of one span kind, over the sampled spans of that kind."""

    key: str
    coverage: float = Field(..., description="Share of the kind's sampled spans with this key")
    type: AttributeValueType
    top_values: List[AttributeValueCount]
    distinct: int = Field(..., description="Distinct values among the sampled spans")
    unique: bool = Field(
        ..., description="Nearly every span has its own value (ids); not useful as a suggestion"
    )


class SpanKindAttributes(BaseModel):
    spans: int = Field(..., description="Sampled spans of this kind")
    attributes: List[SpanAttributeSummary]


class SpanAttributeCatalogue(BaseModel):
    """Attribute keys per span kind, read from a sample of the most recent spans."""

    kinds: Dict[str, SpanKindAttributes]
    sampled_spans: int
    since: datetime


def _present(values: Dict[str, Any]) -> Dict[str, Any]:
    # The stored JSON round-trips as it was: no key it lacked comes back as null.
    return {key: value for key, value in values.items() if value is not None}


class TraceMetricsPhase(BaseModel):
    """One evaluation phase's results on a span: the metrics by name, and how long it took."""

    model_config = ConfigDict(extra="allow")

    execution_time: Optional[float] = None
    metrics: Optional[Dict[str, Any]] = None

    @model_serializer(mode="wrap")
    def _without_absent_keys(self, handler):
        return _present(handler(self))


class TraceMetrics(BaseModel):
    """A root span's stored results: its turn's, the conversation's on the trace's first
    root, and reviewers' turn verdicts. Read from metric_result rows; absent keys stay absent."""

    model_config = ConfigDict(extra="allow")

    turn_metrics: Optional[TraceMetricsPhase] = None
    conversation_metrics: Optional[TraceMetricsPhase] = None
    turn_overrides: Optional[Dict[str, Any]] = None

    @model_serializer(mode="wrap")
    def _without_absent_keys(self, handler):
        return _present(handler(self))


class SpanNode(BaseModel):
    """Span node in trace tree."""

    id: Optional[str] = None
    span_id: str
    span_name: str
    span_kind: str
    span_type: str = SpanType.SPAN
    start_time: datetime
    end_time: datetime
    duration_ms: float
    status_code: str
    status_message: Optional[str]
    attributes: Dict[str, Any]
    # Priced by enrichment, which the frontend cannot reach any other way: the raw
    # attributes carry tokens but never a cost.
    cost_usd: Optional[float] = None
    model_name: Optional[str] = None
    events: List[Dict[str, Any]]
    children: List["SpanNode"] = Field(default_factory=list)

    # Trace metrics. execution/verdict are the source of truth for this
    # span's outcome (app/outcomes.py); trace_metrics is the raw evidence.
    trace_metrics: Optional[TraceMetrics] = None
    execution: str = "not_run"
    verdict: Optional[str] = None
    # Stored results that judged this span: per-span metrics' units, and on a turn's root
    # the results of metrics that judged the turn. Filled by the trace detail only.
    metric_results: List[MetricResultRead] = Field(default_factory=list)

    # Human annotations
    last_annotation: Optional[Dict[str, Any]] = None
    matches_annotation: bool = False
    annotation_summary: Optional[Dict[str, Any]] = None

    # Tags and comments
    tags: Optional[List[TagRead]] = Field(
        default_factory=list, description="Tags associated with this span"
    )
    comments: Optional[List[Comment]] = Field(
        default_factory=list, description="Comments associated with this span"
    )


class TraceDetailResponse(BaseModel):
    """Detailed trace with full span tree."""

    trace_id: str
    project_id: str
    environment: str
    conversation_id: Optional[str] = None
    start_time: datetime
    end_time: datetime
    duration_ms: float
    span_count: int
    error_count: int
    total_tokens: int
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cost_usd: Optional[float] = Field(
        default=None,
        description="Trace cost in USD, or null when there is no figure: enrichment has "
        "not run, or it ran and no model on the trace could be priced. Zero means the "
        "trace was priced and came to nothing.",
    )
    root_spans: List[SpanNode]
    span_verdicts: Dict[str, ResultVerdict] = Field(
        default_factory=dict,
        description="The worst verdict of the stored results that judged each span, by span "
        "id, for the span badges. Worst first: fail, inconclusive, pass, not_applicable. A "
        "conversation's results, a test result's own and per-span metrics' combined results "
        "judged no single span and are not counted here",
    )
    span_citations: Dict[str, List[SpanCitation]] = Field(
        default_factory=dict,
        description="The stored results whose judge cited each span, by span id: a judge "
        "reading the trace names the spans its score rests on. One entry per metric and "
        "source, with the result's verdict",
    )
    trace_results: List[MetricResultRead] = Field(
        default_factory=list,
        description="Stored results about the whole trace rather than one span: a "
        "conversation's, a test result's own (newest result per metric), and per-span "
        "metrics' combined verdicts",
    )

    # Trace metrics evaluation outcome. execution/verdict are the source of
    # truth (see app/outcomes.py); trace_metrics_status is the legacy
    # display name kept alongside them.
    trace_metrics_status: Optional[str] = Field(
        default=None, description="Evaluation status name (Pass/Fail/Error/Inconclusive)"
    )
    execution: str = Field(
        default="not_run",
        description=(
            "not_run | running | ok | error | cancelled -- "
            "did evaluation produce a usable observation"
        ),
    )
    verdict: Optional[str] = Field(
        default=None,
        description="pass | fail | inconclusive -- set only when execution == 'ok'",
    )

    # Human annotations
    last_annotation: Optional[Dict[str, Any]] = None
    matches_annotation: bool = False
    annotation_summary: Optional[Dict[str, Any]] = None

    # Related entities (optional - populated via relationships)
    project: Optional[Project] = Field(default=None, description="Project this trace belongs to")
    endpoint: Optional[Endpoint] = Field(
        default=None,
        description="Endpoint associated with this trace (if from test execution)",
    )
    test_run: Optional[TestRun] = Field(
        default=None,
        description="Test run this trace belongs to (if from test execution)",
    )
    test_result: Optional[TestResult] = Field(
        default=None,
        description="Test result this trace belongs to (if from test execution)",
    )
    test: Optional[Test] = Field(
        default=None, description="Test this trace ran (if from test execution)"
    )


class TraceMetricsResponse(BaseModel):
    """Aggregated metrics for traces."""

    total_traces: int
    enriched_traces: int = Field(
        default=0,
        description="Traces in scope that enrichment has already processed. Fewer than "
        "total_traces means more numbers are still to come",
    )
    priced_traces: int = Field(
        default=0,
        description="Traces carrying a cost figure. Zero alongside traces that have been "
        "enriched means nothing in scope could be priced, which a total of 0.0 alone "
        "cannot distinguish from a scope that genuinely cost nothing",
    )
    total_spans: int
    total_tokens: int
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cost_usd: float
    total_input_cost_usd: float = 0.0
    total_output_cost_usd: float = 0.0
    models_used: List[str] = Field(
        default_factory=list,
        description="Distinct models invoked in scope, read off span attributes so they "
        "are known before enrichment prices the traces",
    )
    providers_used: List[str] = Field(
        default_factory=list,
        description="Distinct providers behind those models. A span that reported none "
        "falls back to what its model implies, then to 'unknown'",
    )
    error_spans: int = Field(
        default=0,
        description="Spans that failed. Sent alongside error_rate because a caller "
        "cannot recover it from the rounded rate -- 3 errors in 11,667 spans rounds "
        "to 0.0003, which reads back as 4",
    )
    error_rate: float
    avg_duration_ms: float
    p50_duration_ms: float
    p95_duration_ms: float
    p99_duration_ms: float
    operation_breakdown: Dict[str, int]  # operation_type -> count


class TraceToolCalls(BaseModel):
    """A trace's tool calls as a test's expected tool calls, read the way the tool-calls rule
    reads them, so a copy passes that rule on the same trace."""

    tool_calls: List[ExpectedToolCall] = Field(
        description="Every call in the trace, in order: the whole run's calls. A call both "
        "recorded and reported in the response counts once",
    )
    per_turn: List[List[ExpectedToolCall]] = Field(
        description="Each turn's calls, for each written message's expect.replies entry",
    )
    turns: int = Field(description="How many turns the trace has")


#: The most traces one production re-score covers.
MAX_RESCORE_TRACES = 500


class TraceRescoreRequest(BaseModel):
    """Start a re-score run: a test run's traces (``test_run_id``), or production traces named
    with ``trace_ids`` or the newest ones matching the filters."""

    model_config = ConfigDict(extra="forbid")

    project_id: UUID4
    trace_ids: Optional[List[str]] = Field(
        default=None, min_length=1, max_length=MAX_RESCORE_TRACES
    )
    since: Optional[datetime] = Field(default=None, description="Traces started at or after this")
    until: Optional[datetime] = Field(default=None, description="Traces started before this")
    environment: Optional[str] = None
    test_run_id: Optional[UUID4] = Field(default=None, description="Re-score this test run")
    metric_ids: Optional[List[UUID4]] = Field(
        default=None,
        min_length=1,
        description="The metrics to judge with, any available in the project: its trace "
        "metrics when left out, or for a test run every scope's",
    )
    metrics: Optional[List[ExecutionMetric]] = Field(
        default=None,
        min_length=1,
        description="A test run's picks, each with an optional target for this re-score only; "
        "in place of metric_ids",
    )
    filter: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description="Target conditions one of a trace's turns must meet, as the project's "
        "production filter takes them",
    )
    evaluation_model_id: Optional[UUID4] = Field(
        default=None, description="The judge model; the project's (or every scope's) when left out"
    )
    limit: int = Field(default=MAX_RESCORE_TRACES, ge=1, le=MAX_RESCORE_TRACES)
    dry_run: bool = False

    @model_validator(mode="after")
    def _one_way_to_pick(self) -> "TraceRescoreRequest":
        filters = (self.since, self.until, self.environment, self.filter)
        picked = self.trace_ids is not None or any(v is not None for v in filters)
        if self.test_run_id is not None and picked:
            raise ValueError("Pass test_run_id alone, or pick production traces, not both")
        if self.trace_ids is not None and any(v is not None for v in filters):
            raise ValueError(
                "Pass trace_ids or the filters (since, until, environment, filter), not both"
            )
        if self.metrics is not None and (self.test_run_id is None or self.metric_ids):
            raise ValueError("metrics picks a test run's metrics, in place of metric_ids")
        return self


class RescoredMetric(BaseModel):
    id: UUID4
    name: str


class TraceRescoreResponse(BaseModel):
    """What a re-score covers; with its run and job once it is queued."""

    traces: int = Field(description="Traces the re-score covers, the newest up to the limit")
    matched: int = Field(description="Traces matching the request, before the limit")
    turns: int = Field(description="Root spans of those traces, one per turn")
    conversations: int = Field(description="Traces that are conversations")
    metrics: List[RescoredMetric]
    job_id: Optional[UUID4] = Field(default=None, description="The job row, for its progress")
    task_id: Optional[str] = Field(default=None, description="For get_job_status")
    test_run_id: Optional[UUID4] = Field(default=None, description="The re-score's run")
    running_job_id: Optional[UUID4] = Field(
        default=None,
        description="A re-score of this project's production traces still queued or running, "
        "on a dry run",
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="One line per chosen metric a stored trace cannot feed",
    )
