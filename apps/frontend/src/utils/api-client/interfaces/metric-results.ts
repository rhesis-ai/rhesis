/**
 * Stored metric results as the API returns them: on a trace's spans and on test results.
 * Matches `MetricResultRead` in the backend's `app/schemas/metric_result.py`.
 */

import type {
  ResultLevel,
  ResultSource,
  ResultVerdict,
} from '@/constants/metric-results';
import type { OverrideMarker } from './test-results';

/**
 * A span a judge reading the trace cited. A span reported in a response, or one of a trace
 * built in memory, has no span id: nothing stored to open.
 */
export interface RelevantSpan {
  /** The span's number in the trace text the judge read: `[3]`. */
  index: number;
  span_id?: string | null;
  kind?: string | null;
  name?: string | null;
}

/** A stored result whose judge cited a span, from the trace detail's `span_citations`. */
export interface SpanCitation {
  metric_name: string;
  metric_id?: string | null;
  source: ResultSource;
  verdict: ResultVerdict;
}

export interface StoredMetricResult {
  id: string;
  source: ResultSource;
  level: ResultLevel;
  metric_id?: string | null;
  metric_name: string;
  /** The target's `on`: `turn`, `conversation`, `tool_call`, ... */
  target?: string | null;
  trace_id?: string | null;
  /** Production only: the turn's root span for turn results. */
  subject_span_id?: string | null;
  /** Unit rows: the judged span. */
  unit_span_id?: string | null;
  /** Unit rows: the unit's place in the judged order; for turns, 0 for the first turn. */
  unit_index?: number | null;
  span_kind?: string | null;
  span_name?: string | null;
  agent_name?: string | null;
  is_successful?: boolean | null;
  not_applicable: boolean;
  score?: number | null;
  score_label?: string | null;
  reason?: string | null;
  /** A rule's measured value. */
  measured?: unknown;
  /** What a rule compared the measured value with. */
  expected?: unknown;
  /** The spans a judge reading the trace cited; absent on older results. */
  relevant_spans?: RelevantSpan[] | null;
  has_override: boolean;
  /** A reviewer's change, with `carried_from` when a re-score carried it here. */
  override?: OverrideMarker | null;
  test_result_id?: string | null;
  test_run_id?: string | null;
  environment?: string | null;
  occurred_at: string;
  verdict: ResultVerdict;
}
