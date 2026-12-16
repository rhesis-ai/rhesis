/**
 * Telemetry API interfaces matching backend schemas
 * from apps/backend/src/rhesis/backend/app/schemas/telemetry.py
 */

import type { Execution, Verdict } from '@/constants/outcomes';
import type { ResultVerdict } from '@/constants/metric-results';
import type { AnnotationSummaryEntry } from './annotation';
import type { SpanCitation, StoredMetricResult } from './metric-results';
import type { MetricResult } from './test-results';

/** One evaluation phase's results on a span. */
export interface TraceMetricsPhase {
  execution_time?: number;
  metrics?: Record<string, MetricResult>;
  [key: string]: unknown;
}

/**
 * `trace.trace_metrics`: turn results on the turn's root span, conversation results on
 * every span of the trace, and reviewers' turn verdicts. Absent keys stay absent.
 */
export interface TraceMetrics {
  turn_metrics?: TraceMetricsPhase;
  conversation_metrics?: TraceMetricsPhase;
  turn_overrides?: Record<string, unknown>;
  [key: string]: unknown;
}

/** Span event with known structure from OpenTelemetry */
export interface SpanEvent {
  name: string;
  timestamp?: string;
  attributes?: Record<string, string | number | boolean>;
  [key: string]: unknown;
}

/**
 * Span node in trace tree with hierarchical children
 */
export interface SpanNode {
  id?: string;
  span_id: string;
  span_name: string;
  span_kind: string;
  /** ai.operation.type, else "llm.invoke" when a model is named, else "span". */
  span_type: string;
  start_time: string;
  end_time: string;
  duration_ms: number;
  status_code: string;
  status_message?: string;
  attributes: Record<string, string | number | boolean>;
  /** Priced by enrichment; absent until a trace has been enriched. */
  cost_usd?: number | null;
  model_name?: string | null;
  events: SpanEvent[];
  children: SpanNode[];
  trace_metrics?: TraceMetrics | null;
  /**
   * Stored results that judged this span: per-span metrics' units, and on a turn's root the
   * metrics that judged the turn. Filled by the trace detail only.
   */
  metric_results?: StoredMetricResult[];
  execution: Execution;
  verdict: Verdict | null;
  last_annotation?: AnnotationSummaryEntry;
  matches_annotation?: boolean;
  annotation_summary?: Record<string, AnnotationSummaryEntry>;
}

/**
 * Trace summary for list view
 */
export interface TraceSummary {
  trace_id: string;
  project_id: string;
  environment: string;
  conversation_id?: string;
  conversation_input?: string;
  start_time: string;
  duration_ms: number;
  span_count: number;
  root_operation: string;
  /** `ai.agent.name` of the listed root span; null when it is not an agent run. */
  agent_name?: string | null;

  // Token usage and cost. Summed over the trace's llm.invoke spans, so a trace with
  // no LLM spans omits them rather than reporting zero.
  total_tokens?: number | null;
  total_input_tokens?: number | null;
  total_output_tokens?: number | null;
  total_cost_usd?: number | null;
  total_input_cost_usd?: number | null;
  total_output_cost_usd?: number | null;

  // What produced those tokens. `models` is empty only when nothing was priced, which
  // is how a caller tells that apart from a trace that genuinely cost nothing.
  models?: string[];
  providers?: string[];

  // Endpoint information (optional)
  endpoint_id?: string;
  endpoint_name?: string;

  // Trace metrics evaluation. execution/verdict are the source of truth
  // (see constants/outcomes.ts); trace_metrics_status is the legacy display
  // name kept alongside them.
  trace_metrics_status?: TraceMetricsStatus;
  execution: Execution;
  verdict: Verdict | null;
  /** When the conversation's metrics run, while they wait for it to go quiet. */
  conversation_quiet_until?: string | null;

  // Human annotations
  has_annotations?: boolean;
  last_annotation?: AnnotationSummaryEntry;
  matches_annotation?: boolean;
}

/**
 * Detailed trace response with full span tree
 */
export interface TraceDetailResponse {
  trace_id: string;
  environment: string;
  conversation_id?: string;
  duration_ms: number;
  span_count: number;
  error_count: number;

  // Token usage and cost across the trace's llm.invoke spans. The detail endpoint
  // has the whole span set, so unlike TraceSummary it always resolves the split.
  total_tokens: number;
  total_input_tokens: number;
  total_output_tokens: number;
  // Null when the trace carries no cost figure: enrichment has not run, or it ran
  // and no model on the trace could be priced. Zero means priced and free.
  total_cost_usd: number | null;

  root_spans: SpanNode[];
  /**
   * The worst verdict of the results that judged each span, by span id, for the badges.
   * Results about the whole trace aren't counted here; they are in `trace_results`.
   */
  span_verdicts?: Record<string, ResultVerdict>;
  /** The results whose judge cited each span, by span id. */
  span_citations?: Record<string, SpanCitation[]>;
  /**
   * Stored results about the whole trace rather than one span: a conversation's, a test
   * result's own (the newest live result per metric) and per-span metrics' combined ones.
   */
  trace_results?: StoredMetricResult[];

  // Trace metrics evaluation. execution/verdict are the source of truth
  // (see constants/outcomes.ts); trace_metrics_status is the legacy display
  // name kept alongside them.
  trace_metrics_status?: TraceMetricsStatus;
  execution: Execution;
  verdict: Verdict | null;

  // Human annotations
  last_annotation?: AnnotationSummaryEntry;
  matches_annotation?: boolean;
  annotation_summary?: Record<string, AnnotationSummaryEntry>;

  // Related entities (optional - populated via relationships)
  project?: {
    id: string;
    name: string;
  };
  endpoint?: {
    id: string;
    name: string;
  };
  test_run?: {
    id: string;
    name?: string;
    nano_id?: string;
  };
  test_result?: {
    id: string;
  };
  test?: {
    id: string;
    nano_id?: string;
  };
}

/**
 * Paginated list response
 */
export interface TraceListResponse {
  traces: TraceSummary[];
  total: number;
}

/**
 * Trace source filter enum
 */
export type TraceSource = 'all' | 'test' | 'operation';

/** Trace types the telemetry API filters by: one exchange or a conversation. */
export const TRACE_TYPES = ['Single-Turn', 'Multi-Turn'] as const;
export type TraceType = 'all' | (typeof TRACE_TYPES)[number];

/** What the app calls each trace type. The API values read like the removed test types. */
export const TRACE_TYPE_LABELS: Record<(typeof TRACE_TYPES)[number], string> = {
  'Single-Turn': 'One turn',
  'Multi-Turn': 'Conversation',
};

/**
 * Evaluation status for trace metrics (Pass/Fail/Error, or Skipped)
 */
export type TraceMetricsStatus = 'Pass' | 'Fail' | 'Error' | 'Skipped';

/** The statuses traces can be filtered by. */
export const TRACE_METRICS_STATUS = {
  PASS: 'Pass' as const,
  FAIL: 'Fail' as const,
  ERROR: 'Error' as const,
};

/** Not evaluated because the organization reached its model token limit. */
export const TRACE_METRICS_SKIPPED = 'Skipped' as const;

/**
 * Query parameters for list endpoint
 */
export interface TraceQueryParams {
  project_id?: string; // Optional - shows all projects if not specified
  environment?: string;
  /** Case-insensitive search across trace ID, operations, endpoint metadata, conversation text */
  search?: string;
  start_time_after?: string;
  start_time_before?: string;
  test_run_id?: string;
  test_result_id?: string;
  test_id?: string;
  conversation_id?: string;
  endpoint_id?: string; // Filter by endpoint ID
  trace_source?: TraceSource; // Filter by trace source (all/test/operation)
  trace_type?: TraceType; // Filter by trace type (all/Single-Turn/Multi-Turn)
  trace_metrics_status?: TraceMetricsStatus;
  /** Repeatable: a trace matches if any of its priced calls used one of these. */
  provider?: string[];
  /** Repeatable: a trace matches if any of its spans ran one of these agents. */
  agent?: string[];
  limit?: number;
  offset?: number;
  sort_by?: string;
  sort_order?: 'asc' | 'desc';
}

/**
 * One span in the spans list (GET /telemetry/spans).
 */
export interface SpanSummary {
  id: string;
  span_id: string;
  trace_id: string;
  parent_span_id?: string | null;
  is_root: boolean;
  project_id: string;
  span_name: string;
  span_type: string;
  /** The tool, agent or model the span names, if any. */
  name?: string | null;
  /** Name of the trace's first root span. */
  trace_name?: string | null;
  start_time: string;
  duration_ms: number;
  /** Built from what a response reported: `duration_ms` is not a measurement. */
  reported?: boolean;
  status_code: string;
  environment: string;
  conversation_id?: string | null;
  test_run_id?: string | null;
  test_result_id?: string | null;
  test_id?: string | null;
  model?: string | null;
  /** Set only when the span names a model. */
  provider?: string | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  /** Null when the span reported no tokens at all. */
  total_tokens?: number | null;
  /** Null until enrichment prices the span; only LLM calls are priced. */
  cost_usd?: number | null;
}

export interface SpanListResponse {
  spans: SpanSummary[];
  total: number;
  limit: number;
  offset: number;
}

/**
 * Filters shared by GET /telemetry/spans and GET /telemetry/spans/facets.
 * Test ids, trace_source and trace_type match every span of a matching trace.
 */
export interface SpanFilterParams {
  project_id?: string;
  span_type?: string[];
  span_name?: string[];
  /** Case-insensitive substring of span name, span ID or trace ID. */
  search?: string;
  is_root?: boolean;
  status_code?: string;
  environment?: string;
  start_time_after?: string;
  start_time_before?: string;
  duration_min_ms?: number;
  duration_max_ms?: number;
  test_run_id?: string;
  test_result_id?: string;
  test_id?: string;
  trace_type?: TraceType; // Filter by trace type (all/Single-Turn/Multi-Turn)
  trace_source?: TraceSource;
  model?: string[];
  provider?: string[];
  /** Matches spans whose own `ai.agent.name` is one of these. */
  agent?: string[];
  /** Matches spans whose own `ai.tool.name` is one of these. */
  tool?: string[];
  /**
   * A metric target as JSON (`config.target`): only the spans it picks,
   * matched as the metric's evaluation matches them.
   */
  target?: string;
}

/** One value of an attribute, with how many sampled spans carry it. */
export interface AttributeValueCount {
  value: string;
  count: number;
  /** The value was cut to fit: never offer it for an exact match. */
  truncated: boolean;
}

/** One attribute key of one span kind, over that kind's sampled spans. */
export interface SpanAttributeSummary {
  key: string;
  /** Share of the kind's sampled spans that carry the key, 0 to 1. */
  coverage: number;
  type: string;
  top_values: AttributeValueCount[];
  distinct: number;
  /** Nearly every span has its own value (ids): a poor suggestion. */
  unique: boolean;
}

export interface SpanKindAttributes {
  spans: number;
  attributes: SpanAttributeSummary[];
}

/** `GET /telemetry/attributes`: attribute keys per span kind, from recent spans. */
export interface SpanAttributeCatalogue {
  kinds: Record<string, SpanKindAttributes>;
  sampled_spans: number;
  since: string;
}

export interface SpanAttributeCatalogueParams {
  project_id: string;
  kind?: string;
  days?: number;
  limit?: number;
}

export interface SpanQueryParams extends SpanFilterParams {
  limit?: number;
  offset?: number;
  sort_by?: string;
  sort_order?: 'asc' | 'desc';
}

export interface SpanFacetValue {
  value: string;
  count: number;
}

/** Each facet ignores its own filter, so a selected type still lists the others. */
export interface SpanFacetsResponse {
  span_types: SpanFacetValue[];
  span_names: SpanFacetValue[];
  /** More names exist than name_limit returned. */
  span_names_truncated: boolean;
  models: SpanFacetValue[];
  agents: SpanFacetValue[];
}

/**
 * Aggregated metrics response
 */
export interface TraceMetricsResponse {
  total_traces: number;
  /** Traces enrichment has processed. Below total_traces, more numbers are coming. */
  enriched_traces: number;
  /** Traces carrying a cost figure. Zero means nothing here could be priced, which
   *  a total_cost_usd of 0 on its own cannot distinguish from a scope that was free. */
  priced_traces: number;
  total_spans: number;
  total_tokens: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  total_input_cost_usd: number;
  total_output_cost_usd: number;
  /** Distinct models invoked in scope, read off span attributes so they are known
   *  before enrichment prices the traces. */
  models_used: string[];
  /** Distinct providers behind those models, in the same order, so index 0 of each
   *  names one model and the provider that served it. */
  providers_used: string[];
  /** Spans that failed. Sent rather than derived: error_rate is rounded, so
   *  multiplying it back by total_spans rebuilds the wrong integer. */
  error_spans: number;
  error_rate: number;
  avg_duration_ms: number;
  p50_duration_ms: number;
  p95_duration_ms: number;
  p99_duration_ms: number;
  operation_breakdown: Record<string, number>;
}
