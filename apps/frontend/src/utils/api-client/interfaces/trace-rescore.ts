/** The most traces one re-score covers; mirrors `MAX_RESCORE_TRACES` in the backend. */
export const MAX_RESCORE_TRACES = 500;

/** `POST /telemetry/rescore`: a test run, or production traces by id or the newest
 * matching the filters. */
export interface TraceRescoreRequest {
  project_id: string;
  trace_ids?: string[];
  since?: string;
  until?: string;
  environment?: string;
  test_run_id?: string;
  /** Any metrics available in the project; its trace metrics when left out. */
  metric_ids?: string[];
  /** The judge; the project's evaluation model when left out. */
  evaluation_model_id?: string;
  limit?: number;
  dry_run?: boolean;
}

export interface RescoredMetric {
  id: string;
  name: string;
}

/** What a re-score covers; its run and job are set once it starts. */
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
  test_run_id: string | null;
  /** A re-score of this project's production traces still queued or running,
   * reported on a dry run. */
  running_job_id?: string | null;
  /** One line per chosen metric a stored trace cannot feed. */
  warnings?: string[];
}

/** The trace counts on the re-score job's `job_metadata`. */
export const RESCORE_COUNT = {
  RESCORED: 'rescored',
  FAILED: 'failed',
} as const;

/** One metric's results so far, in traces, as the job reports them. */
export interface RescoreMetricCount {
  passed: number;
  failed: number;
  /** Missing, like the two below, from the counts of older jobs. */
  error?: number;
  not_applicable?: number;
  /** Traces it finished on without a pass or a fail. */
  inconclusive?: number;
}

/**
 * The re-score job's `job_metadata`, mirroring the backend's `RescoreMetadata`.
 *
 * `metrics` holds metric names, not ids, because that is what the stored results on a
 * span are keyed by and what `metric_counts` is keyed by.
 */
export interface RescoreJobMetadata {
  rescored?: number;
  failed?: number;
  traces?: number;
  metrics?: string[];
  metric_counts?: Record<string, RescoreMetricCount>;
}
