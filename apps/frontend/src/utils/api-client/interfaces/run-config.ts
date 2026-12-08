import type { MetricTarget } from './metric';

/**
 * Enum for tracking the source of metrics used in a test execution.
 * Must match the backend MetricsSource enum in schemas/test_set.py
 */
export enum MetricsSource {
  REQUIREMENT = 'requirement',
  TEST_SET = 'test_set',
  EXECUTION_TIME = 'execution_time',
}

/**
 * Helper to get display label for MetricsSource
 */
export function getMetricsSourceLabel(source: MetricsSource | string): string {
  switch (source) {
    case MetricsSource.REQUIREMENT:
      return 'Requirement';
    case MetricsSource.TEST_SET:
      return 'Test Set';
    case MetricsSource.EXECUTION_TIME:
      return 'Chosen for this run';
    default:
      return 'Unknown';
  }
}

/**
 * Execution metric stored in a run's run_config
 */
export interface ExecutionMetric {
  id: string;
  name: string;
  /** What the metric judges in this run only, in place of its saved target. */
  target?: MetricTarget;
}

/** What a re-score judged again: a test run's traces, or a production window. */
export interface RunRescore {
  source_run_id?: string;
  window?: {
    environment?: string;
    from?: string;
    to?: string;
    /** Target conditions one of a trace's turns met. */
    filter?: Record<string, unknown>[];
    trace_ids?: string[];
    limit?: number;
  };
}

/** The settings a run executed with, stored on the run as `run_config`. */
export interface RunConfig {
  execution_mode?: 'Parallel' | 'Sequential';
  metrics?: ExecutionMetric[];
  metrics_source?: MetricsSource;
  execution_model_id?: string;
  evaluation_model_id?: string;
  evaluation_model_name?: string;
  tests_tagged?: string[];
  tests_tagged_match?: string;
  parameters_ref?: Record<string, string>;
  /** Set on a re-score: the run or production window it judged again. */
  rescore?: RunRescore;
  only_test_ids?: string[];
  /** The experiment parameters the run resolved when it was created. */
  parameters?: Record<string, unknown>;
  parameter_version?: string;
  parameter_experiment_id?: string;
  parameter_experiment_name?: string;
  parameter_experiment_visibility?: string;
  parameter_source?: string;
  parameter_source_environment?: string;
  parameter_schema?: Record<string, unknown>;
  [key: string]: unknown;
}
