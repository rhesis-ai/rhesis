/**
 * Isolation tests for resolve requirement when `testRunIds` is empty.
 * Kept separate so we can mock `resolveInsightsQueryTestRunIds` without
 * affecting URL/format unit tests.
 */
jest.mock('../requirement-insights-utils', () => ({
  ...jest.requireActual('../requirement-insights-utils'),
  resolveInsightsQueryTestRunIds: jest.fn(),
}));

const mockGetInsightsIds = jest.fn().mockResolvedValue({
  entity: 'test_result',
  ids: ['test-1'],
});

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getInsightsClient: () => ({
      getInsightsIds: mockGetInsightsIds,
    }),
  })),
}));

import { resolveInsightsQueryTestRunIds } from '../requirement-insights-utils';
import { fetchFailedTestIdsForInsights } from '../insights-failed-tests';

const mockResolve = resolveInsightsQueryTestRunIds as jest.Mock;

describe('fetchFailedTestIdsForInsights resolution', () => {
  beforeEach(() => {
    mockResolve.mockReset();
    mockGetInsightsIds.mockClear();
    mockGetInsightsIds.mockResolvedValue({
      entity: 'test_result',
      ids: ['test-1'],
    });
  });

  it('resolves empty testRunIds via resolveInsightsQueryTestRunIds', async () => {
    mockResolve.mockResolvedValue(['run-a', 'run-b']);

    const ids = await fetchFailedTestIdsForInsights({
      endpointId: 'ep-1',
      runFilterMode: 'timeRange',
      timeRange: '1m',
      testRunIds: [],
      includeExperiments: false,
      runTags: [],
    });

    expect(mockResolve).toHaveBeenCalledWith({
      endpointId: 'ep-1',
      runFilterMode: 'timeRange',
      timeRange: '1m',
      testRunIds: [],
      includeExperiments: false,
      runTags: [],
    });
    expect(mockGetInsightsIds).toHaveBeenCalledWith({
      entity: 'test_result',
      test_run_ids: ['run-a', 'run-b'],
      outcome: 'fail',
    });
    expect(ids).toEqual(['test-1']);
  });

  it('asks for 100 runs at a time and merges the test IDs', async () => {
    const runIds = Array.from({ length: 250 }, (_, i) => `run-${i}`);
    mockResolve.mockResolvedValue(runIds);
    mockGetInsightsIds
      .mockResolvedValueOnce({ entity: 'test_result', ids: ['a', 'b'] })
      .mockResolvedValueOnce({ entity: 'test_result', ids: ['b', 'c'] })
      .mockResolvedValueOnce({ entity: 'test_result', ids: ['a'] });

    const ids = await fetchFailedTestIdsForInsights({
      endpointId: 'ep-1',
      runFilterMode: 'timeRange',
      timeRange: '1m',
      testRunIds: [],
      includeExperiments: false,
      runTags: [],
      requirementId: 'req-1',
    });

    expect(ids).toEqual(['a', 'b', 'c']);
    const calls = mockGetInsightsIds.mock.calls.map(([params]) => params);
    expect(calls.map(params => params.test_run_ids)).toEqual([
      runIds.slice(0, 100),
      runIds.slice(100, 200),
      runIds.slice(200),
    ]);
    for (const params of calls) {
      expect(params).toMatchObject({
        outcome: 'fail',
        requirement_ids: ['req-1'],
      });
    }
  });

  it('uses provided testRunIds without calling resolve', async () => {
    const ids = await fetchFailedTestIdsForInsights({
      endpointId: 'ep-1',
      runFilterMode: 'testRuns',
      timeRange: '1m',
      testRunIds: ['run-1'],
      includeExperiments: false,
      runTags: [],
    });

    expect(mockResolve).not.toHaveBeenCalled();
    expect(mockGetInsightsIds).toHaveBeenCalledWith({
      entity: 'test_result',
      test_run_ids: ['run-1'],
      outcome: 'fail',
    });
    expect(ids).toEqual(['test-1']);
  });

  it('uses metric entity when metricName is set', async () => {
    const ids = await fetchFailedTestIdsForInsights({
      endpointId: 'ep-1',
      runFilterMode: 'testRuns',
      timeRange: '1m',
      testRunIds: ['run-1'],
      includeExperiments: false,
      runTags: [],
      metricName: 'Accuracy',
      requirementId: 'beh-1',
      outcome: 'all',
    });

    expect(mockGetInsightsIds).toHaveBeenCalledWith({
      entity: 'metric',
      test_run_ids: ['run-1'],
      outcome: 'all',
      requirement_ids: ['beh-1'],
      metric_names: ['Accuracy'],
    });
    expect(ids).toEqual(['test-1']);
  });
});
