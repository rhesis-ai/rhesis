import React from 'react';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';
import { useRequirementInsightsData } from '../useRequirementInsightsData';

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'tok' },
    status: 'authenticated',
  }),
}));

jest.mock('../../utils/requirement-insights-utils', () => ({
  ...jest.requireActual('../../utils/requirement-insights-utils'),
  buildRequirementColumns: jest.fn(() => []),
}));

function insightsResponse(runCount = 2) {
  const summaryRow = { passed: 10, failed: 10, pass_rate: 50 };
  return {
    runs: {
      entity: 'test_run',
      dimensions: [],
      measures: ['count'],
      rows: [{ count: runCount }],
    },
    summary: {
      entity: 'test_result',
      dimensions: [],
      measures: ['count', 'passed', 'failed', 'pass_rate'],
      rows: [summaryRow],
    },
    requirements: {
      entity: 'test_result',
      dimensions: ['requirement'],
      measures: ['count', 'passed', 'failed', 'pass_rate'],
      rows: [],
    },
    topics: {
      entity: 'test_result',
      dimensions: ['requirement', 'topic'],
      measures: ['count', 'passed', 'failed', 'pass_rate'],
      rows: [],
    },
    metrics: {
      entity: 'metric',
      dimensions: ['requirement', 'metric'],
      measures: ['count', 'passed', 'failed', 'pass_rate'],
      rows: [],
    },
    allRequirements: {
      entity: 'test_result',
      dimensions: ['requirement'],
      measures: ['count', 'passed', 'failed', 'pass_rate'],
      rows: [],
    },
  };
}

const mockGetInsightsQuery = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getInsightsClient: () => ({ getInsightsQuery: mockGetInsightsQuery }),
  })),
}));

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return React.createElement(
      QueryClientProvider,
      { client: queryClient },
      children
    );
  };
}

describe('useRequirementInsightsData', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockGetInsightsQuery.mockReset();
    mockGetInsightsQuery.mockResolvedValue(insightsResponse());
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('resolves summary from the query response', async () => {
    const filters = {
      ...DEFAULT_INSIGHTS_FILTERS,
      endpointId: 'ep-1',
    };

    const { result } = renderHook(() => useRequirementInsightsData(filters), {
      wrapper: createWrapper(),
    });

    jest.advanceTimersByTime(300);

    await waitFor(() => {
      expect(result.current.loading).toBe(false);
    });

    expect(result.current.summary?.failed).toBe(10);
    expect(result.current.summary?.passed).toBe(10);
  });

  it('says there are no runs when none count', async () => {
    mockGetInsightsQuery.mockResolvedValue(insightsResponse(0));
    const filters = { ...DEFAULT_INSIGHTS_FILTERS, endpointId: 'ep-1' };

    const { result } = renderHook(() => useRequirementInsightsData(filters), {
      wrapper: createWrapper(),
    });
    jest.advanceTimersByTime(300);

    await waitFor(() => expect(result.current.noRuns).toBe(true));
  });

  it("drops the previous endpoint's numbers when the next one fails", async () => {
    const filters = { ...DEFAULT_INSIGHTS_FILTERS, endpointId: 'ep-1' };

    const { result, rerender } = renderHook(
      ({ endpointId }) =>
        useRequirementInsightsData({ ...filters, endpointId }),
      { initialProps: { endpointId: 'ep-1' }, wrapper: createWrapper() }
    );
    jest.advanceTimersByTime(300);
    await waitFor(() => expect(result.current.summary?.failed).toBe(10));

    mockGetInsightsQuery.mockRejectedValueOnce(new Error('Insights is down'));
    rerender({ endpointId: 'ep-2' });
    jest.advanceTimersByTime(300);

    await waitFor(() => expect(result.current.error).toBe('Insights is down'));
    expect(result.current.summary).toBeNull();
    expect(result.current.columns).toEqual([]);
    expect(result.current.requirementOptions).toEqual([]);
  });

  it('does not fetch when enabled is false, even with a valid endpointId', async () => {
    const { result } = renderHook(
      () =>
        useRequirementInsightsData(
          {
            ...DEFAULT_INSIGHTS_FILTERS,
            endpointId: 'ep-1',
          },
          false
        ),
      { wrapper: createWrapper() }
    );

    jest.advanceTimersByTime(300);

    expect(result.current.loading).toBe(false);
    expect(result.current.summary).toBeNull();
    expect(mockGetInsightsQuery).not.toHaveBeenCalled();
  });

  it('starts fetching once enabled flips from false to true', async () => {
    const filters = {
      ...DEFAULT_INSIGHTS_FILTERS,
      endpointId: 'ep-1',
    };

    const { result, rerender } = renderHook(
      ({ enabled }) => useRequirementInsightsData(filters, enabled),
      { initialProps: { enabled: false }, wrapper: createWrapper() }
    );

    jest.advanceTimersByTime(300);
    expect(mockGetInsightsQuery).not.toHaveBeenCalled();

    rerender({ enabled: true });
    jest.advanceTimersByTime(300);

    await waitFor(() => {
      expect(result.current.loading).toBe(false);
    });
    expect(mockGetInsightsQuery).toHaveBeenCalledTimes(1);
  });

  it('shows zero data when requirementIds is explicitly filtered to nothing', async () => {
    const filters = {
      ...DEFAULT_INSIGHTS_FILTERS,
      endpointId: 'ep-1',
      requirementIds: [], // explicitly unchecked every requirement -- not "no filter"
    };

    const { result } = renderHook(() => useRequirementInsightsData(filters), {
      wrapper: createWrapper(),
    });

    jest.advanceTimersByTime(300);

    await waitFor(() => {
      expect(result.current.loading).toBe(false);
    });

    // The mocked query response reports passed:10/failed:10 -- if these
    // assertions ever pass because the hook forgot to call the API at all,
    // that's still correct; the point is the *result* must be zero either way.
    expect(result.current.summary).toEqual({
      total: 0,
      passed: 0,
      failed: 0,
      pass_rate: null,
    });
    expect(result.current.columns).toEqual([]);
  });

  it('shows zero data when statusIds is explicitly filtered to nothing', async () => {
    const filters = {
      ...DEFAULT_INSIGHTS_FILTERS,
      endpointId: 'ep-1',
      statusIds: [], // explicitly unchecked every status
    };

    const { result } = renderHook(() => useRequirementInsightsData(filters), {
      wrapper: createWrapper(),
    });

    jest.advanceTimersByTime(300);

    await waitFor(() => {
      expect(result.current.loading).toBe(false);
    });

    expect(result.current.summary).toEqual({
      total: 0,
      passed: 0,
      failed: 0,
      pass_rate: null,
    });
    expect(result.current.columns).toEqual([]);
  });

  it('renders a server seed without fetching until the filters change', async () => {
    const filters = {
      ...DEFAULT_INSIGHTS_FILTERS,
      endpointId: 'ep-1',
    };
    const seed = {
      filters,
      data: {
        summary: { total: 4, passed: 3, failed: 1, pass_rate: 75 },
        columns: [],
        requirementOptions: [],
        noRuns: false,
      },
    };

    const { result, rerender } = renderHook(
      ({ filters: current }) => useRequirementInsightsData(current, true, seed),
      { initialProps: { filters }, wrapper: createWrapper() }
    );

    expect(result.current.loading).toBe(false);
    expect(result.current.summary?.failed).toBe(1);
    jest.advanceTimersByTime(300);
    expect(mockGetInsightsQuery).not.toHaveBeenCalled();

    rerender({ filters: { ...filters, timeRange: '7d' as const } });
    jest.advanceTimersByTime(300);

    await waitFor(() => {
      expect(mockGetInsightsQuery).toHaveBeenCalledTimes(1);
    });
  });

  it('treats the same run tags in another order as the same query', () => {
    const filters = {
      ...DEFAULT_INSIGHTS_FILTERS,
      endpointId: 'ep-1',
      runTags: ['b', 'a'],
    };
    const seed = {
      filters: { ...filters, runTags: ['a', 'b'] },
      data: {
        summary: { total: 1, passed: 1, failed: 0, pass_rate: 100 },
        columns: [],
        requirementOptions: [],
        noRuns: false,
      },
    };

    const { result } = renderHook(
      () => useRequirementInsightsData(filters, true, seed),
      { wrapper: createWrapper() }
    );

    expect(result.current.loading).toBe(false);
    jest.advanceTimersByTime(300);
    expect(mockGetInsightsQuery).not.toHaveBeenCalled();
  });
});
