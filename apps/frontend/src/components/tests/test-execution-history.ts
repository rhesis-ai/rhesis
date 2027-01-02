import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  getEffectiveTestResultStatus,
  settlingTrial,
} from '@/utils/test-result-status';
import { applicableMetrics, type TestResultStatus } from '@/constants/outcomes';

import type { ApiClientFactory } from '@/utils/api-client/client-factory';

export interface TestExecutionHistoryRow {
  id: string;
  testRunId: string;
  testRunName: string;
  /** The backend-computed outcome for this execution. */
  status: TestResultStatus;
  passed: boolean;
  passedMetrics: number;
  totalMetrics: number;
  executedAt: string;
  /** Which of the run's trials this is, from 0. */
  trialIndex?: number;
}

export function mapTestResultToHistoryRow(
  result: TestResultDetail,
  testRunNamesMap: Map<string, string>
): TestExecutionHistoryRow {
  // Per-metric counts stay local -- they are display detail ("2/3 passed"),
  // not the execution's outcome. The outcome itself comes from the backend,
  // so a reviewed or errored run reads the same here as everywhere else.
  // Not applicable metrics count neither way, as in the result drawer.
  const metricValues = Object.values(
    applicableMetrics(result.test_metrics?.metrics)
  );
  const passedMetrics = metricValues.filter(m => m.is_successful).length;
  const totalMetrics = metricValues.length;
  const status = getEffectiveTestResultStatus(result);

  return {
    id: result.id,
    testRunId: result.test_run_id || 'unknown',
    testRunName: result.test_run_id
      ? result.test_run?.name ||
        testRunNamesMap.get(result.test_run_id) ||
        result.test_run_id
      : 'unknown',
    status,
    passed: status === 'Pass',
    passedMetrics,
    totalMetrics,
    executedAt: result.created_at,
    trialIndex: result.trial_index,
  };
}

export function dedupeHistoryByTestRun(
  rows: TestExecutionHistoryRow[]
): TestExecutionHistoryRow[] {
  const sorted = [...rows].sort(
    (a, b) =>
      new Date(b.executedAt).getTime() - new Date(a.executedAt).getTime()
  );

  const trialsByRun = new Map<string, Map<number, TestExecutionHistoryRow>>();
  sorted.forEach(item => {
    const trials = trialsByRun.get(item.testRunId) ?? new Map();
    const index = item.trialIndex ?? 0;
    if (!trials.has(index)) trials.set(index, item);
    trialsByRun.set(item.testRunId, trials);
  });
  const settled = [...trialsByRun.values()].map(trials =>
    settlingTrial([...trials.values()], ({ status }) => status)
  );

  return settled.sort(
    (a, b) =>
      new Date(b.executedAt).getTime() - new Date(a.executedAt).getTime()
  );
}

const MAX_RESULTS = 100;

/**
 * The test's most recent results, one row per test run. Runs the results
 * endpoint doesn't embed are looked up individually so every row has a name.
 * Shared by the server prefetch and the client hook.
 */
export async function fetchTestExecutionHistory(
  factory: ApiClientFactory,
  testId: string
): Promise<TestExecutionHistoryRow[]> {
  const results = await factory.getTestResultsClient().getTestResults({
    filter: `test_id eq '${testId}'`,
    limit: MAX_RESULTS,
    skip: 0,
    sort_by: 'created_at',
    sort_order: 'desc',
    stripConversation: true,
  });

  const testRunNames = new Map<string, string>();
  for (const result of results.data) {
    // An embedded run is the run itself: one without a name has none to look up.
    if (result.test_run_id && result.test_run) {
      testRunNames.set(
        result.test_run_id,
        result.test_run.name || result.test_run_id
      );
    }
  }

  const missingTestRunIds = [
    ...new Set(
      results.data
        .filter(
          (r): r is typeof r & { test_run_id: string } =>
            !!r.test_run_id && !testRunNames.has(r.test_run_id)
        )
        .map(r => r.test_run_id)
    ),
  ];

  if (missingTestRunIds.length > 0) {
    const testRunsClient = factory.getTestRunsClient();
    const testRuns = await Promise.allSettled(
      missingTestRunIds.map(id => testRunsClient.getTestRun(id))
    );
    testRuns.forEach((result, index) => {
      const id = missingTestRunIds[index];
      testRunNames.set(
        id,
        result.status === 'fulfilled' ? result.value.name || id : id
      );
    });
  }

  const rows = dedupeHistoryByTestRun(
    results.data.map(result => mapTestResultToHistoryRow(result, testRunNames))
  );
  // The limit can cut off the oldest run's first trials, and one of them may have failed.
  const oldest = results.data.at(-1);
  const cutOff = results.data.length === MAX_RESULTS && !!oldest?.trial_index;
  return cutOff && rows.length > 1
    ? rows.filter(row => row.testRunId !== oldest.test_run_id)
    : rows;
}
