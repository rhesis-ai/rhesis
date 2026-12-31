/** Groups of test runs: one run per test set, started together or by a schedule. */

/** Statuses a group has until every run in it ends. Mirrors the backend. */
export const BATCH_RUNNING_STATUSES: readonly string[] = ['Queued', 'Progress'];

/** A running group's page refetches this often. */
export const BATCH_REFETCH_MS = 5_000;

/** Fallback poll for a run's grid while live ticks are arriving, in case one
 * goes missing and leaves a finished run looking mid-flight. */
export const BATCH_BACKSTOP_REFETCH_MS = 20_000;

/** How many earlier groups the Compare with list offers. */
export const BATCH_COMPARE_LIMIT = 20;

/** What a batch is called when it has neither a name nor a set tag. */
export const DEFAULT_BATCH_TITLE = 'Test run batch';

export const BATCH_TAB = {
  SUMMARY: 'summary',
  RUNS: 'runs',
  CONFIGURATION: 'configuration',
} as const;
export type BatchTab = (typeof BATCH_TAB)[keyof typeof BATCH_TAB];

export const BATCH_TAB_PARAM = 'tab';

/** Where each run's metrics came from, in words. */
export const METRICS_SOURCE_LABEL: Record<string, string> = {
  requirement: 'From the requirements of each test',
  test_set: 'Set on the test set',
  test_set_and_requirement: 'Set on the test set and on single requirements',
  execution_time: 'Picked when the runs started',
};

/** How times show on the group page. */
export const BATCH_TIME_FORMAT = 'D MMM YYYY, HH:mm';
