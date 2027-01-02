import { UUID } from 'crypto';
import { UserReference, Status } from './tests';
import { TestConfigurationDetail } from './test-configuration';
import { Tag } from './tag';
import type { WithPermittedActions } from '@/types/affordances';
import type { TestRunBatchSummary } from './test-run-batch';
import type { VersionInfoSource } from '@/constants/version-info';
import type { RunOrigin } from '@/constants/run-origin';

/**
 * Run attributes the UI reads by name. The index signature keeps this assignable wherever a
 * plain Record was used before, while letting consumers narrow without casting.
 */
export interface TestRunAttributes {
  version_info?: Record<string, unknown>;
  version_info_source?: VersionInfoSource;
  /** Metrics the run judged on none of its tests, and why. */
  left_out_metrics?: LeftOutMetric[];
  /** How often each test played; absent when once. */
  trials?: number;
  [key: string]: unknown;
}

/** A metric the run left out because it can't judge any of the run's tests. */
export interface LeftOutMetric {
  id: string | null;
  name: string;
  reason: string;
}

// Base interfaces for TestRun
export interface TestRunBase {
  name?: string;
  attributes?: TestRunAttributes;
  test_configuration_id?: UUID;
  experiment_id?: UUID;
  tags?: Tag[];
}

export type TestRunCreate = TestRunBase;

export type TestRunUpdate = Partial<TestRunBase>;

export interface TestRun extends TestRunBase, WithPermittedActions {
  id: UUID;
  origin?: RunOrigin;
  created_at: string;
  updated_at: string;
}

export interface TestRunDetail extends TestRun {
  name?: string;
  /** The run's project, which its traces belong to. */
  project_id?: string | null;
  /** The branch a development run was started on. */
  dev_work?: { branch: string } | null;
  user?: UserReference;
  status?: Status;
  test_configuration?: TestConfigurationDetail;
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
  /** Tests played several times of which some trials passed and others failed. */
  mixed_tests?: number;
  /** Over those tests' trials; 0 in a run that played each test once. */
  trials_passed?: number;
  trials_judged?: number;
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
  /** Scored on every multi-turn test by the platform, not set on a requirement. */
  builtin?: boolean;
  verdicts: string;
  overrides: string;
  passed: number;
  failed: number;
  pending: number;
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

/** Something failing trials did and passing trials of the same tests didn't. */
export interface FailureDifference {
  what: string;
  /** Counts as text, such as "21 of 21". */
  failing: string;
  passing: string;
  /** A failing test result of the current run that shows it. */
  example?: string;
}

/** What goes together with the tests that now fail. */
export interface ComparisonExplanation {
  differences: FailureDifference[];
  /** What a model added. Missing until one was asked, empty when it found nothing more. */
  model?: { summary?: string | null; differences?: FailureDifference[] };
  /** Why no model could look. */
  note?: string;
}

export interface RunComparison {
  verdict: ComparisonVerdictValue;
  run?: { trials?: number };
  baseline?: { trials?: number };
  metrics?: ComparedMetric[];
  runs_needed?: string;
  tests_matched?: number;
  explanation?: ComparisonExplanation;
  /** One verdict over the tests the file holds out, by how often they passed every check. */
  held_out?: Omit<ComparedMetric, 'name'>;
}
