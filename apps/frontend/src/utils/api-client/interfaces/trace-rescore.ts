/** The most traces one re-score covers; mirrors `MAX_RESCORE_TRACES` in the backend. */
export const MAX_RESCORE_TRACES = 500;

/** `POST /telemetry/rescore`: traces by id, or the newest matching the filters. */
export interface TraceRescoreRequest {
  project_id: string;
  trace_ids?: string[];
  since?: string;
  until?: string;
  environment?: string;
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
  traces: number;
  turns: number;
  conversations: number;
  metrics: RescoredMetric[];
  job_id: string | null;
  task_id: string | null;
}
