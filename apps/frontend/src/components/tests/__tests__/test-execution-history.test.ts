import {
  dedupeHistoryByTestRun,
  fetchTestExecutionHistory,
  mapTestResultToHistoryRow,
  TestExecutionHistoryRow,
} from '../test-execution-history';
import { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type { ApiClientFactory } from '@/utils/api-client/client-factory';

function makeRow(
  overrides: Partial<TestExecutionHistoryRow>
): TestExecutionHistoryRow {
  return {
    id: 'result-1',
    testRunId: 'run-1',
    testRunName: 'run-one',
    status: 'Pass',
    passed: true,
    passedMetrics: 2,
    totalMetrics: 2,
    executedAt: '2026-07-01T10:00:00Z',
    ...overrides,
  };
}

describe('mapTestResultToHistoryRow', () => {
  it('computes pass when all metrics succeed', () => {
    const result = {
      id: 'a1111111-1111-4111-8111-111111111111',
      test_run_id: 'b1111111-1111-4111-8111-111111111111',
      updated_at: '2026-07-01T10:00:00Z',
      test_configuration_id: 'c1111111-1111-4111-8111-111111111111',
      created_at: '2026-07-01T10:00:00Z',
      execution: 'ok',
      verdict: 'pass',
      test_metrics: {
        metrics: {
          a: { is_successful: true },
          b: { is_successful: true },
        },
        execution_time: 1,
      },
    } as unknown as TestResultDetail;

    const row = mapTestResultToHistoryRow(
      result,
      new Map([['b1111111-1111-4111-8111-111111111111', 'spinning-caracal']])
    );

    expect(row.status).toBe('Pass');
    expect(row.passed).toBe(true);
    expect(row.passedMetrics).toBe(2);
    expect(row.totalMetrics).toBe(2);
    expect(row.testRunName).toBe('spinning-caracal');
  });

  it('leaves not applicable metrics out of the counts', () => {
    const result = {
      id: 'a1111111-1111-4111-8111-111111111111',
      test_run_id: 'b1111111-1111-4111-8111-111111111111',
      created_at: '2026-07-01T10:00:00Z',
      verdict: 'pass',
      test_metrics: {
        metrics: {
          a: { is_successful: true },
          b: {
            is_successful: null,
            not_applicable: true,
            reason: 'No response',
          },
        },
        execution_time: 1,
      },
    } as unknown as TestResultDetail;

    const row = mapTestResultToHistoryRow(result, new Map());

    expect(row.passedMetrics).toBe(1);
    expect(row.totalMetrics).toBe(1);
  });

  it('prefers expanded test_run name over lookup map', () => {
    const result = {
      id: 'a1111111-1111-4111-8111-111111111111',
      test_run_id: 'b1111111-1111-4111-8111-111111111111',
      test_run: {
        id: 'b1111111-1111-4111-8111-111111111111',
        name: 'embedded-run-name',
      },
      updated_at: '2026-07-01T10:00:00Z',
      test_configuration_id: 'c1111111-1111-4111-8111-111111111111',
      created_at: '2026-07-01T10:00:00Z',
      execution: 'error',
      verdict: null,
      test_metrics: { metrics: {}, execution_time: 0 },
    } as unknown as TestResultDetail;

    const row = mapTestResultToHistoryRow(
      result,
      new Map([['b1111111-1111-4111-8111-111111111111', 'map-name']])
    );

    expect(row.testRunName).toBe('embedded-run-name');
  });

  it('computes fail when any metric fails', () => {
    const result = {
      id: 'd2222222-2222-4222-8222-222222222222',
      test_run_id: 'e2222222-2222-4222-8222-222222222222',
      updated_at: '2026-07-02T10:00:00Z',
      test_configuration_id: 'c1111111-1111-4111-8111-111111111111',
      created_at: '2026-07-02T10:00:00Z',
      execution: 'ok',
      verdict: 'fail',
      test_metrics: {
        metrics: {
          a: { is_successful: true },
          b: { is_successful: false },
        },
        execution_time: 1,
      },
    } as unknown as TestResultDetail;

    const row = mapTestResultToHistoryRow(result, new Map());

    expect(row.status).toBe('Fail');
    expect(row.passed).toBe(false);
    expect(row.passedMetrics).toBe(1);
    expect(row.totalMetrics).toBe(2);
  });
});

describe('dedupeHistoryByTestRun', () => {
  it('keeps the most recent result per test run', () => {
    const rows = [
      makeRow({
        id: 'older',
        testRunId: 'run-1',
        executedAt: '2026-07-01T10:00:00Z',
      }),
      makeRow({
        id: 'newer',
        testRunId: 'run-1',
        executedAt: '2026-07-06T10:00:00Z',
      }),
      makeRow({
        id: 'other-run',
        testRunId: 'run-2',
        executedAt: '2026-07-05T10:00:00Z',
      }),
    ];

    const deduped = dedupeHistoryByTestRun(rows);

    expect(deduped).toHaveLength(2);
    expect(deduped.map(row => row.id)).toEqual(['newer', 'other-run']);
  });

  it('fails a run with one failed trial', () => {
    const rows = (['Pass', 'Fail', 'Pass'] as const).map((status, trialIndex) =>
      makeRow({ id: `trial-${trialIndex}`, status, trialIndex })
    );
    expect(dedupeHistoryByTestRun(rows).map(row => row.id)).toEqual([
      'trial-1',
    ]);
  });
});

describe('fetchTestExecutionHistory', () => {
  function factoryWith(results: Partial<TestResultDetail>[]) {
    const getTestResults = jest.fn().mockResolvedValue({ data: results });
    const getTestRun = jest.fn().mockResolvedValue({ name: 'looked-up' });
    const factory = {
      getTestResultsClient: () => ({ getTestResults }),
      getTestRunsClient: () => ({ getTestRun }),
    } as unknown as ApiClientFactory;
    return { factory, getTestResults, getTestRun };
  }

  it('leaves out the oldest run when the limit cut off some of its trials', async () => {
    const trial = (run: number, trial: number) => ({
      id: `${run}-${trial}`,
      test_run_id: `run-${run}`,
      test_run: { name: `run-${run}` },
      trial_index: trial,
      created_at: '2027-01-01T00:00:00Z',
    });
    // 33 runs of 3 trials, and only the last trial of the one before them.
    const loaded = Array.from({ length: 100 }, (_, index) =>
      trial(Math.floor(index / 3), 2 - (index % 3))
    ) as unknown as Partial<TestResultDetail>[];
    const rows = await fetchTestExecutionHistory(
      factoryWith(loaded).factory,
      't'
    );
    expect(rows).toHaveLength(33);
    expect(rows.map(row => row.testRunId)).not.toContain('run-33');
  });

  it('asks for results without transcripts and skips runs it already has', async () => {
    const { factory, getTestResults, getTestRun } = factoryWith([
      {
        id: 'r1',
        test_run_id: 'run-1',
        test_run: { id: 'run-1', name: null },
        created_at: '2026-07-01T10:00:00Z',
      } as unknown as TestResultDetail,
    ]);

    const rows = await fetchTestExecutionHistory(factory, 'test-1');

    expect(getTestResults).toHaveBeenCalledWith(
      expect.objectContaining({ stripConversation: true })
    );
    expect(getTestRun).not.toHaveBeenCalled();
    expect(rows[0].testRunName).toBe('run-1');
  });

  it('looks up a run the results do not embed', async () => {
    const { factory, getTestRun } = factoryWith([
      {
        id: 'r1',
        test_run_id: 'run-2',
        created_at: '2026-07-01T10:00:00Z',
      } as unknown as TestResultDetail,
    ]);

    const rows = await fetchTestExecutionHistory(factory, 'test-1');

    expect(getTestRun).toHaveBeenCalledWith('run-2');
    expect(rows[0].testRunName).toBe('looked-up');
  });
});
