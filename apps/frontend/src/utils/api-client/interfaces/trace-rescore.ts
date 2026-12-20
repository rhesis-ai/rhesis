/** The most traces one re-score covers; mirrors `MAX_RESCORE_TRACES` in the backend. */
export const MAX_RESCORE_TRACES = 500;

/** `POST /telemetry/rescore`: traces by id, or the newest matching the filters. */
export interface TraceRescoreRequest {
  project_id: string;
  trace_ids?: string[];
  since?: string;
  until?: string;
  environment?: string;
  test_run_id?: string;
  metric_ids?: string[];
  limit?: number;
  dry_run?: boolean;
}

export interface RescoredMetric {
  id: string;
  name: string;
}

/** What a re-score covers; `job_id` is set once it is queued. */
export interface TraceRescoreResponse {
  /** The newest matching traces, up to the limit. */
  traces: number;
  /** How many traces matched before the limit. */
  matched: number;
  turns: number;
  conversations: number;
  metrics: RescoredMetric[];
  job_id: string | null;
  task_id: string | null;
  /** A re-score of this project still queued or running, reported on a dry run. */
  running_job_id?: string | null;
  /** One line per chosen metric a stored trace cannot feed. */
  warnings?: string[];
}

/** Keys of the re-score job's `job_metadata`. */
export const RESCORE_COUNT = {
  RESCORED: 'rescored',
  FAILED: 'failed',
  METRICS: 'metric_counts',
} as const;

/** One metric's verdicts so far, as the job reports them. */
export interface RescoreMetricCount {
  passed: number;
  failed: number;
}
