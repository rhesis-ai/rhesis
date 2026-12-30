import { UUID } from 'crypto';
import { UserReference } from './tests';
import type { StatusReference } from './status';
import type { ExecutionMetric, RunConfig } from './run-config';
import type { Endpoint } from './endpoint';
import type { TestSet } from './test-set';
import { Tag } from './tag';
import type { WithPermittedActions } from '@/types/affordances';
import type { TestRunBatchSummary } from './test-run-batch';
import type { VersionInfoSource } from '@/constants/version-info';

/**
 * Run attributes the UI reads by name. The index signature keeps this assignable wherever a
 * plain Record was used before, while letting consumers narrow without casting.
 */
export interface TestRunAttributes {
  version_info?: Record<string, unknown>;
  version_info_source?: VersionInfoSource;
  /** Metrics some of the run's tests couldn't be judged by, and why. */
  left_out_metrics?: LeftOutMetric[];
  [key: string]: unknown;
}

/** A metric left out of a test's verdict, such as a turn metric on unstamped turns. */
export interface LeftOutMetric {
  id: string | null;
  name: string;
  reason: string;
}

// Base interfaces for TestRun
export interface TestRunBase {
  name?: string;
  attributes?: TestRunAttributes;
  endpoint_id?: UUID;
  test_set_id?: UUID;
  schedule_id?: UUID | null;
  run_config?: RunConfig;
  experiment_id?: UUID;
  tags?: Tag[];
}

export type TestRunCreate = TestRunBase;

export type TestRunUpdate = Partial<TestRunBase>;

export interface TestRun extends TestRunBase, WithPermittedActions {
  id: UUID;
  created_at: string;
  updated_at: string;
}

export interface TestRunDetail extends TestRun {
  name?: string;
  /** The run's project, which its traces belong to. */
  project_id?: string | null;
  user?: UserReference;
  status?: StatusReference;
  endpoint?: Endpoint;
  test_set?: TestSet;
  /** The schedule that started the run; still named after it is deleted. */
  schedule?: { id: UUID; name?: string | null } | null;
  /** The run a re-score judged again; null for any other run. */
  rescore_source?: { id: UUID; name?: string | null } | null;
  counts?: {
    comments: number;
    tasks: number;
    /** Both set on list rows only -- the detail route does not compute them. */
    annotated_tests?: number;
    corrected_tests?: number;
  };
  stats?: {
    total: number;
    passed: number;
    failed?: number;
    errors?: number;
    cancelled?: number;
  };
  usage?: TestRunUsage;
  /**
   * Set on a list row standing in for a whole batch (`group_batches`). The row is the
   * batch's first run; `stats`, `usage` and `counts` are then summed over the batch, and
   * `tags` are every run's labels, each once.
   */
  batch?: TestRunBatchSummary;
}

/**
 * Token and cost totals aggregated from a run's traces, and the models behind them.
 *
 * The numbers are always present on a list row; `models` being empty is what separates
 * "this run traced nothing" from "it traced something that cost nothing", so the grid
 * keys its dash off that rather than off a zero.
 */
export interface TestRunUsage {
  total_tokens: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_cost_usd: number;
  total_input_cost_usd: number;
  total_output_cost_usd: number;
  models: string[];
  providers: string[];
}

/** Which experiment parameter versions a run started again uses. */
export const PARAMETER_VERSIONS = {
  /** The versions the run resolved when it started. */
  RUN: 'run',
  /** What the experiment or environment points at now. */
  CURRENT: 'current',
} as const;

export type ParameterVersions =
  (typeof PARAMETER_VERSIONS)[keyof typeof PARAMETER_VERSIONS];

/** Start a run, or a batch, again with the same settings. */
export interface RunAgainRequest {
  /** Only the tests that failed or errored. */
  failures_only?: boolean;
  parameter_versions?: ParameterVersions;
}

export interface RunAgainResult {
  test_run_id: string;
  test_run_name: string | null;
  task_id: string | null;
}

/** Re-score a run: judge its traces again, without calling the endpoint. */
export interface RescoreRequest {
  metrics?: ExecutionMetric[];
  evaluation_model_id?: string;
}

export interface RescoreResult extends RunAgainResult {
  /** The run whose traces the re-score judges again. */
  source_run_id: string;
}

export interface BatchRunAgainResult {
  batch_id: string;
  members: Omit<RunAgainResult, 'task_id'>[];
}

export interface TestRunBulkDeleteResponse {
  deleted_ids: string[];
  not_found_ids: string[];
  forbidden_ids: string[];
}

export interface VerdictKpis {
  pass_rate: number | null;
  tests_executed: number;
  tests_total: number;
  verdicts_resolved: number;
  verdicts_planned: number;
  failures: number;
  annotations_count: number;
}

export interface VerdictRequirement {
  id: string | null;
  name: string;
  metric_keys: string[];
  /** Each test's own outcome, one char per column, 'X' outside this requirement. */
  test_status: string;
}

export interface VerdictRow {
  requirement_id: string | null;
  metric_key: string;
  metric_name: string;
  metric_id: string | null;
  ambiguous: boolean;
  /** The simulated user's goal verdict, on runs from before Goal Achievement became a metric. */
  builtin?: boolean;
  verdicts: string;
  overrides: string;
  passed: number;
  failed: number;
  pending: number;
  /** It judged none of its tests: each lacks something it needs. */
  checked_nothing?: boolean;
}

export interface VerdictMatrix {
  test_run_id: string;
  project_id: string | null;
  status: string;
  is_terminal: boolean;
  version: number;
  test_ids: string[] | null;
  test_status: string;
  /**
   * Execution phase offsets in deciseconds from the run's timing origin,
   * aligned to test_ids' order. null where a phase wasn't reached or wasn't
   * recorded; the whole array is null when no timing exists (an old run whose
   * cache lapsed, or one too large to be worth animating), in which case the
   * grid renders settled.
   */
  test_started_ds: (number | null)[] | null;
  test_generated_ds: (number | null)[] | null;
  test_resolved_ds: (number | null)[] | null;
  /** How far into the run the server is, same units and origin. */
  elapsed_ds: number | null;
  requirements: VerdictRequirement[];
  rows: VerdictRow[];
  kpis: VerdictKpis;
}

/** Rhesis's verdict on a run against a baseline, from GET /test_runs/{id}/comparisons. */
export type ComparisonVerdictValue =
  | 'better'
  | 'worse'
  | 'not_distinguishable'
  | 'too_few_tests';

export interface ComparedMetric {
  name: string;
  tests: number;
  /** Pass rates from 0 to 1. */
  before: number;
  after: number;
  delta: number;
  /** Half-width of the noise band, in the same 0 to 1 units. */
  noise: number;
  p: number;
  verdict: ComparisonVerdictValue;
}

export interface RunComparison {
  verdict: ComparisonVerdictValue;
  metrics?: ComparedMetric[];
  runs_needed?: string;
  tests_matched?: number;
}
