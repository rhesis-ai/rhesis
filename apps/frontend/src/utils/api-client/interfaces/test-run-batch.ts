import type { ScheduleRunSettings } from './test-run-schedule';

/** Run several test sets, or every set carrying a tag, against one endpoint. */
export interface TestRunBatchCreate {
  test_set_ids?: string[];
  test_set_tag?: string;
  endpoint_id: string;
  /** Each test set runs once per entry; empty runs each set once. */
  experiments?: { experiment_id: string; version: string }[];
  run_settings?: ScheduleRunSettings & { reference_test_run_id?: string };
}

export interface TestRunBatchMember {
  test_set_id: string;
  test_set_name: string;
  experiment_id: string | null;
  version: string | null;
  test_configuration_id: string;
  test_run_id: string | null;
  test_run_name: string | null;
}

/** `batch_id` is null when the group is a single run. */
export interface TestRunBatch {
  batch_id: string | null;
  test_set_tag: string | null;
  members: TestRunBatchMember[];
}

// --- reading a group ---------------------------------------------------------

export interface BatchRef {
  id: string;
  name: string | null;
}

/** A set a batch ran, with its type ("Single-Turn", …). */
export interface BatchTestSetRef extends BatchRef {
  type?: string | null;
}

/** An experiment version a batch ran. */
export interface BatchExperimentRef {
  experiment_id: string;
  name: string | null;
  version: string | null;
}

/** Results so far, summed over runs. `total_tests` is what will run. */
export interface BatchTotals {
  total_tests: number;
  results: number;
  passed: number;
  failed: number;
  errors: number;
  total_cost_usd: number;
}

/** A test set the batch left out because it had nothing to run. */
export interface SkippedTestSet {
  test_set: string;
  reason: string;
}

export interface TestRunBatchSummary {
  batch_id: string;
  /** Given when the batch starts; batches from before names have none. */
  name?: string | null;
  created_at: string;
  skipped?: SkippedTestSet[];
  test_set_tag: string | null;
  tests_tagged: string[];
  /** Queued or Progress until every run ends; Failed only when all failed. */
  status: string;
  /** The sets the batch ran, each once, in run order. */
  test_sets: BatchTestSetRef[];
  /** The experiment versions the batch ran, each once, in run order. */
  experiments?: BatchExperimentRef[];
  run_count: number;
  runs_done: number;
  endpoint: BatchRef | null;
  schedule: BatchRef | null;
  trigger: string;
  totals: BatchTotals;
}

export interface TestRunBatchRun {
  id: string;
  name: string | null;
  status: string | null;
  test_set: BatchRef | null;
  experiment_id: string | null;
  version: string | null;
  started_at: string | null;
  completed_at: string | null;
  totals: BatchTotals;
}

export interface TestRunBatchSettings {
  /** What a run naming no model of its own is given, for saying what "Default" points at. */
  default_execution_model: string | null;
  default_evaluation_model: string | null;
  execution_mode: string | null;
  /** How often each test plays. */
  repeats?: number;
  metrics_source: string | null;
  metrics: BatchRef[];
  execution_model_id: string | null;
  evaluation_model_id: string | null;
  experiments: { experiment_id: string; version: string | null }[];
}

export interface TestRunBatchDetail extends TestRunBatchSummary {
  runs: TestRunBatchRun[];
  settings: TestRunBatchSettings;
  /** The batch before this one: from the same tag or schedule, else over the same test sets. */
  previous_batch_id: string | null;
}

export interface TestRunBatchListParams {
  test_set_tag?: string;
  schedule_id?: string;
  /** Only batches that ran every one of these test sets. */
  test_set_ids?: string[];
  /** Only groups started before this ISO time. */
  before?: string;
  skip?: number;
  limit?: number;
}
