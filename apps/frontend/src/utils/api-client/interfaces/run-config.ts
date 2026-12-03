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
  reference_test_run_id?: string;
  is_rescore?: boolean;
  only_test_ids?: string[];
  [key: string]: unknown;
}
