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
}
