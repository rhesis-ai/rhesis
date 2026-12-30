import { QueryClient } from '@tanstack/react-query';
import {
  fetchInsightsFailedTestIds,
  fetchInsightsQueryTestRunIds,
  toInsightsFailedTestIdsScope,
  toInsightsTestRunIdsScope,
} from '../useInsightsFailedTestIds';

jest.mock(
  '@/app/(protected)/insights/utils/requirement-insights-utils',
  () => ({
    resolveInsightsQueryTestRunIds: jest.fn(),
  })
);

jest.mock('@/app/(protected)/insights/utils/insights-failed-tests', () => ({
  fetchFailedTestIdsForInsights: jest.fn(),
}));

import { resolveInsightsQueryTestRunIds } from '@/app/(protected)/insights/utils/requirement-insights-utils';
import { fetchFailedTestIdsForInsights } from '@/app/(protected)/insights/utils/insights-failed-tests';

const mockResolve = resolveInsightsQueryTestRunIds as jest.Mock;
const mockFetchIds = fetchFailedTestIdsForInsights as jest.Mock;

describe('toInsightsFailedTestIdsScope', () => {
  it('normalizes omitted outcome and failed to the same key', () => {
    const base = {
      endpointId: 'ep-1',
      runFilterMode: 'timeRange' as const,
      timeRange: '1m' as const,
      testRunIds: [] as string[],
      includeExperiments: false,
      runTags: [],
    };
    expect(toInsightsFailedTestIdsScope(base).outcome).toBe('failed');
    expect(
      toInsightsFailedTestIdsScope({ ...base, outcome: 'failed' }).outcome
    ).toBe('failed');
    expect(
      toInsightsFailedTestIdsScope({ ...base, outcome: 'all' }).outcome
    ).toBe('all');
  });

  it('sorts testRunIds for stable keys', () => {
    const scope = toInsightsFailedTestIdsScope({
      endpointId: 'ep-1',
      runFilterMode: 'testRuns',
      timeRange: '1m',
      testRunIds: ['b', 'a'],
      includeExperiments: false,
      runTags: [],
    });
    expect(scope.testRunIds).toEqual(['a', 'b']);
  });
});

describe('fetchInsightsFailedTestIds', () => {
  beforeEach(() => {
    mockResolve.mockReset();
    mockFetchIds.mockReset();
  });

  it('reuses the React Query cache across callers with the same scope', async () => {
    mockResolve.mockResolvedValue(['run-1']);
    mockFetchIds.mockResolvedValue(['t1', 't2']);

    const queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false, staleTime: 5 * 60_000 },
      },
    });
    const filters = {
      endpointId: 'ep-1',
      runFilterMode: 'timeRange' as const,
      timeRange: '1m' as const,
      testRunIds: [] as string[],
      includeExperiments: false,
      runTags: [],
      outcome: 'failed' as const,
    };

    const first = await fetchInsightsFailedTestIds(queryClient, filters);
    const second = await fetchInsightsFailedTestIds(queryClient, filters);

    expect(first).toEqual(['t1', 't2']);
    expect(second).toEqual(['t1', 't2']);
    expect(mockResolve).toHaveBeenCalledTimes(1);
    expect(mockFetchIds).toHaveBeenCalledTimes(1);
  });
});

describe('fetchInsightsQueryTestRunIds', () => {
  beforeEach(() => {
    mockResolve.mockReset();
  });

  const base = {
    endpointId: 'ep-1',
    runFilterMode: 'timeRange' as const,
    timeRange: '1m' as const,
    testRunIds: [] as string[],
    includeExperiments: false,
    runTags: [] as string[],
  };

  it('sorts testSetIds in the test-run-ids scope key and separates different test sets', () => {
    expect(toInsightsTestRunIdsScope(base).testSetIds).toEqual([]);
    expect(
      toInsightsTestRunIdsScope({ ...base, testSetIds: ['ts-b', 'ts-a'] })
        .testSetIds
    ).toEqual(['ts-a', 'ts-b']);
    expect(
      toInsightsTestRunIdsScope({ ...base, testSetIds: ['ts-1'] })
    ).not.toEqual(toInsightsTestRunIdsScope({ ...base, testSetIds: ['ts-2'] }));
  });

  it('separates React Query cache entries by testSetIds and passes sorted testSetIds', async () => {
    mockResolve
      .mockResolvedValueOnce(['run-a'])
      .mockResolvedValueOnce(['run-b']);

    const queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false, staleTime: 5 * 60_000 },
      },
    });

    const first = await fetchInsightsQueryTestRunIds(queryClient, {
      ...base,
      testSetIds: ['ts-2', 'ts-1'],
    });
    const cached = await fetchInsightsQueryTestRunIds(queryClient, {
      ...base,
      testSetIds: ['ts-1', 'ts-2'],
    });
    const other = await fetchInsightsQueryTestRunIds(queryClient, {
      ...base,
      testSetIds: ['ts-3'],
    });

    expect(first).toEqual(['run-a']);
    expect(cached).toEqual(['run-a']);
    expect(other).toEqual(['run-b']);
    expect(mockResolve).toHaveBeenCalledTimes(2);
    expect(mockResolve).toHaveBeenNthCalledWith(1, {
      ...base,
      testSetIds: ['ts-1', 'ts-2'],
    });
    expect(mockResolve).toHaveBeenNthCalledWith(2, {
      ...base,
      testSetIds: ['ts-3'],
    });

    const keys = queryClient
      .getQueryCache()
      .getAll()
      .map(q => q.queryKey);
    expect(keys).toHaveLength(2);
    expect(keys[0]).not.toEqual(keys[1]);
  });
});
