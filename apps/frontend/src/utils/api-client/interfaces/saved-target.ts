import type { UUID } from 'crypto';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';

/**
 * A named target in a project that metrics reference by id. It holds what to
 * judge, never a pass rule: each metric keeps its own.
 */
export interface SavedTarget {
  id: UUID;
  name: string;
  description?: string | null;
  /** A target as `config.target` holds it, without aggregate or min_share. */
  target: MetricTarget;
  project_id?: UUID | null;
  user_id?: UUID | null;
  updated_by_id?: UUID | null;
  created_at?: string;
  updated_at?: string;
  /** What it picks, in words, names in backticks; no pass rule. */
  target_summary?: string | null;
  target_summary_short?: string | null;
  /** How many live metrics use it. */
  metric_count: number;
}

/** A created or updated saved target, with what the write noticed. */
export interface SavedTargetSaved extends SavedTarget {
  warnings?: string[];
  /** The metrics whose target the update changed, by name. */
  metrics_updated?: string[];
}

export interface SavedTargetCreate {
  name: string;
  description?: string | null;
  target: MetricTarget;
}

export interface SavedTargetUpdate {
  name?: string;
  description?: string | null;
  target?: MetricTarget;
}

/** A metric that uses a saved target. */
export interface SavedTargetUsage {
  id: UUID;
  name: string;
  class_name?: string | null;
  backend_type?: string | null;
  /** The metric's own pass rule as a sentence. */
  pass_rule_summary?: string | null;
}

/** The saved target a metric follows, on the metric. */
export interface SavedTargetReference {
  id: UUID;
  name: string;
}

/** Which part of a target a proposed condition sets. */
export const PROPOSED_PART = {
  KIND: 'kind',
  NAME: 'name',
  WITHIN: 'within',
  WHERE: 'where',
} as const;
export type ProposedPart = (typeof PROPOSED_PART)[keyof typeof PROPOSED_PART];

/** One condition "Evaluate spans like this" proposes from a span. */
export interface ProposedCondition {
  part: ProposedPart;
  /** The condition in words, names in backticks. */
  label: string;
  field?: string | null;
  op?: string | null;
  value?: string | number | boolean | null;
  /** Proposed on; the others are offered off. */
  checked: boolean;
  note?: string | null;
}

/** `GET /telemetry/spans/{id}/target_proposal`. */
export interface SpanTargetProposal {
  span_id: string;
  /** The preset for the span's kind, such as `tool_call`. */
  preset?: string | null;
  conditions: ProposedCondition[];
  /** Attribute keys different on every call, never proposed. */
  left_out: string[];
  /** Null when the ticked conditions pick nothing. */
  target: MetricTarget | null;
  target_summary?: string | null;
}
