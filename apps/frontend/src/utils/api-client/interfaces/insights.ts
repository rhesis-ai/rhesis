/** Registry entities exposed by Insights endpoints — see backend `services/insights/registry.py`. */
export type InsightsEntity =
  | 'test_result'
  | 'metric'
  | 'test_run'
  | 'test'
  | 'trace'
  /** One row per span or turn a per-unit metric judged, from tests and production. */
  | 'metric_unit';

/** One named sub-query in a POST /insights/query request. */
export interface InsightsQuery {
  entity: InsightsEntity;
  group_by?: string[];
  measures?: string[];
  filters?: Record<string, string[]>;
  months?: number;
  start_date?: string;
  end_date?: string;
  /** Bucket size when grouping by `period`. */
  time_grain?: InsightsTimeGrain;
  /** Dimensions or measures to sort by; prefix with `-` for descending. */
  order_by?: string[];
  limit?: number;
  /** Drop groups with fewer rows than this. */
  min_count?: number;
}

export type InsightsTimeGrain = 'day' | 'week' | 'month' | 'quarter' | 'year';

/** Body of POST /insights/query: label -> query (no wrapping `queries` key). */
export type InsightsQueryRequest = Record<string, InsightsQuery>;

/**
 * One aggregated row: the requested `group_by` dimension values plus the requested
 * measures. A dimension backed by an entity also returns `<dimension>_id`. Values
 * can be booleans (`is_unrun`, `has_error`) or null (a test with no topic, a
 * trace from outside a test run).
 */
export type InsightsRow = Record<string, string | number | boolean | null>;

export interface InsightsResponse {
  entity: string;
  dimensions: string[];
  measures: string[];
  rows: InsightsRow[];
  time_grain?: InsightsTimeGrain | null;
}

/** Response of POST /insights/query: label -> envelope (no wrapping `results` key). */
export type InsightsQueryResponse = Record<string, InsightsResponse>;

export type InsightsOutcome = 'pass' | 'fail' | 'all';

export interface InsightsIdsParams {
  entity: InsightsEntity;
  outcome?: InsightsOutcome;
  months?: number;
  start_date?: string;
  end_date?: string;
  test_run_ids?: string[];
  requirement_ids?: string[];
  impact_ids?: string[];
  requirement_parent_ids?: string[];
  // First parts of the topic path
  categories?: string[];
  topic_ids?: string[];
  status_ids?: string[];
  test_ids?: string[];
  test_type_ids?: string[];
  user_ids?: string[];
  assignee_ids?: string[];
  owner_ids?: string[];
  prompt_ids?: string[];
  test_set_ids?: string[];
  tags?: string[];
  metric_names?: string[];
  endpoint_ids?: string[];
  executor_ids?: string[];
}

export interface InsightsIdsResponse {
  entity: string;
  ids: string[];
}
