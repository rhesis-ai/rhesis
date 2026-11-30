import React from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  TARGET_PREVIEW_DEBOUNCE_MS,
  TARGET_AVAILABILITY_DAYS,
  TARGET_PREVIEW_TRACES,
  useMetricTargetPreview,
  useTargetAvailability,
} from '../useMetricTargetBuilder';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';

jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));

const mockPreview = jest.fn();
const mockAvailability = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({
      previewMetricTarget: mockPreview,
      getTargetAvailability: mockAvailability,
    }),
  })),
}));

function wrapper({ children }: { children: React.ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  jest.useFakeTimers();
  mockPreview.mockReset();
  mockPreview.mockResolvedValue({
    traces: 1,
    matching_traces: 1,
    units: 1,
    not_applicable_traces: 0,
    samples: [],
  });
});

afterEach(() => jest.useRealTimers());

describe('useMetricTargetPreview', () => {
  it('previews the opened target at once, then edits once they stop', async () => {
    const { result, rerender } = renderHook(
      ({ target }: { target: MetricTarget | null }) =>
        useMetricTargetPreview('project-1', target),
      {
        wrapper,
        initialProps: { target: { on: 'turn' } as MetricTarget | null },
      }
    );
    expect(result.current.pending).toBe(false);
    await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(1));

    rerender({ target: { on: 'retrieval' } });
    rerender({ target: { on: 'tool_call' } });
    expect(result.current.pending).toBe(true);
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS - 1);
    });
    expect(mockPreview).toHaveBeenCalledTimes(1);

    act(() => {
      jest.advanceTimersByTime(1);
    });
    await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(2));
    expect(mockPreview.mock.calls[1][0]).toEqual({
      project_id: 'project-1',
      target: { on: 'tool_call' },
      traces: TARGET_PREVIEW_TRACES,
    });
    expect(result.current.pending).toBe(false);
  });

  it('previews nothing for an incomplete draft or without a project', () => {
    renderHook(() => useMetricTargetPreview('project-1', null), { wrapper });
    renderHook(() => useMetricTargetPreview(null, { on: 'turn' }), { wrapper });
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS * 2);
    });
    expect(mockPreview).not.toHaveBeenCalled();
  });

  it('sends the metric to estimate with the target', async () => {
    renderHook(
      () =>
        useMetricTargetPreview(
          'project-1',
          { on: 'tool_call' },
          { metric_id: 'metric-1' }
        ),
      { wrapper }
    );

    await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(1));
    expect(mockPreview.mock.calls[0][0]).toEqual({
      project_id: 'project-1',
      target: { on: 'tool_call' },
      traces: TARGET_PREVIEW_TRACES,
      metric_id: 'metric-1',
    });
  });
});

describe('useTargetAvailability', () => {
  beforeEach(() => {
    mockAvailability.mockReset();
    mockAvailability.mockResolvedValue({
      since: '2026-11-24T00:00:00Z',
      endpoints: [],
      more_endpoints: false,
      partial: false,
    });
  });

  it('reads the endpoints for the target over the report days', async () => {
    renderHook(() => useTargetAvailability('project-1', { on: 'retrieval' }), {
      wrapper,
    });

    await waitFor(() => expect(mockAvailability).toHaveBeenCalledTimes(1));
    expect(mockAvailability.mock.calls[0][0]).toEqual({
      project_id: 'project-1',
      target: { on: 'retrieval' },
      days: TARGET_AVAILABILITY_DAYS,
    });
  });

  it('reads nothing for an incomplete draft', () => {
    renderHook(() => useTargetAvailability('project-1', null), { wrapper });
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS * 2);
    });
    expect(mockAvailability).not.toHaveBeenCalled();
  });
});
