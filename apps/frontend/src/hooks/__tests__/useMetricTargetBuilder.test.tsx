import React from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  TARGET_PREVIEW_DEBOUNCE_MS,
  TARGET_AVAILABILITY_DAYS,
  TARGET_ESTIMATE_DEBOUNCE_MS,
  TARGET_PREVIEW_TRACES,
  TARGET_WORDS_DEBOUNCE_MS,
  useMetricTargetPreview,
  usePreloadTargetWords,
  useTargetAvailability,
  useTargetWords,
} from '../useMetricTargetBuilder';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';

jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));

const mockPreview = jest.fn();
const mockAvailability = jest.fn();
const mockWords = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({
      previewMetricTarget: mockPreview,
      getTargetAvailability: mockAvailability,
      getTargetWords: mockWords,
    }),
  })),
}));

/** One query client for every hook a test renders, so they share its cache. */
function sharedWrapper() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return function Shared({ children }: { children: React.ReactNode }) {
    return (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    );
  };
}

function wrapper({ children }: { children: React.ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  jest.useFakeTimers();
  mockWords.mockReset();
  mockWords.mockImplementation((targets: MetricTarget[]) =>
    Promise.resolve(
      targets.map(target => ({
        target_summary: `each ${target.on}`,
        target_summary_short: `each ${target.on}`,
        pass_rule_summary: null,
        suggested_name: null,
      }))
    )
  );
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
    expect(result.current.targetStale).toBe(false);
    await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(1));

    rerender({ target: { on: 'retrieval' } });
    rerender({ target: { on: 'tool_call' } });
    expect(result.current.targetStale).toBe(true);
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
    // Fresh once the answer for this target is in.
    await waitFor(() => expect(result.current.targetStale).toBe(false));
  });

  it('previews nothing for an incomplete draft or without a project', () => {
    renderHook(() => useMetricTargetPreview('project-1', null), { wrapper });
    renderHook(() => useMetricTargetPreview(null, { on: 'turn' }), { wrapper });
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS * 2);
    });
    expect(mockPreview).not.toHaveBeenCalled();
  });
});

describe('useMetricTargetPreview with a metric and an endpoint', () => {
  it('asks for the preview and the estimate in one request', async () => {
    renderHook(
      () =>
        useMetricTargetPreview(
          'project-1',
          { on: 'tool_call' },
          { subject: { metric_id: 'metric-1' }, endpointId: 'endpoint-1' }
        ),
      { wrapper }
    );

    await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(1));
    expect(mockPreview.mock.calls[0][0]).toEqual({
      project_id: 'project-1',
      target: { on: 'tool_call' },
      traces: TARGET_PREVIEW_TRACES,
      endpoint_id: 'endpoint-1',
      metric_id: 'metric-1',
    });
  });

  it('waits longer for typed criteria, and keeps the counts current meanwhile', async () => {
    type Props = { prompt: string };
    const { result, rerender } = renderHook(
      ({ prompt }: Props) =>
        useMetricTargetPreview(
          'project-1',
          { on: 'turn' },
          { subject: { metric: { evaluation_prompt: prompt } } }
        ),
      { wrapper, initialProps: { prompt: 'a' } }
    );
    await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(1));

    rerender({ prompt: 'ab' });
    expect(result.current.targetStale).toBe(false);
    expect(result.current.estimateStale).toBe(true);
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS);
    });
    expect(mockPreview).toHaveBeenCalledTimes(1);
    act(() => {
      jest.advanceTimersByTime(
        TARGET_ESTIMATE_DEBOUNCE_MS - TARGET_PREVIEW_DEBOUNCE_MS
      );
    });
    await waitFor(() => expect(mockPreview).toHaveBeenCalledTimes(2));
  });

  it('holds the request until it is ready', () => {
    renderHook(
      () =>
        useMetricTargetPreview('project-1', { on: 'turn' }, { ready: false }),
      { wrapper }
    );
    act(() => {
      jest.advanceTimersByTime(TARGET_ESTIMATE_DEBOUNCE_MS * 2);
    });
    expect(mockPreview).not.toHaveBeenCalled();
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

describe('useTargetWords', () => {
  it('words the opened target at once, then edits once they stop', async () => {
    const { result, rerender } = renderHook(
      ({ target }: { target: MetricTarget | null }) => useTargetWords(target),
      {
        wrapper: sharedWrapper(),
        initialProps: { target: { on: 'turn' } as MetricTarget | null },
      }
    );
    await waitFor(() =>
      expect(result.current.data?.target_summary).toBe('each turn')
    );
    expect(mockWords).toHaveBeenCalledTimes(1);

    rerender({ target: { on: 'tool_call', name: 'issue' } });
    expect(result.current.pending).toBe(true);
    act(() => {
      jest.advanceTimersByTime(TARGET_WORDS_DEBOUNCE_MS - 1);
    });
    expect(mockWords).toHaveBeenCalledTimes(1);

    act(() => {
      jest.advanceTimersByTime(1);
    });
    await waitFor(() => expect(mockWords).toHaveBeenCalledTimes(2));
  });

  it('answers from what the preload read, without asking again', async () => {
    const wrapped = sharedWrapper();
    renderHook(
      () =>
        usePreloadTargetWords([
          { on: 'turn' },
          { on: 'retrieval' },
        ] as MetricTarget[]),
      { wrapper: wrapped }
    );
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS);
    });
    await waitFor(() => expect(mockWords).toHaveBeenCalledTimes(1));
    // Both in the one request, which reads no traces.
    expect(mockWords.mock.calls[0][0]).toHaveLength(2);

    const { result } = renderHook(
      () => useTargetWords({ on: 'retrieval' } as MetricTarget),
      { wrapper: wrapped }
    );

    expect(result.current.data?.target_summary).toBe('each retrieval');
    expect(result.current.pending).toBe(false);
    expect(mockWords).toHaveBeenCalledTimes(1);
  });

  it('asks only about the targets it has no words for', async () => {
    const wrapped = sharedWrapper();
    const { rerender } = renderHook(
      ({ targets }: { targets: MetricTarget[] }) =>
        usePreloadTargetWords(targets),
      {
        wrapper: wrapped,
        initialProps: { targets: [{ on: 'turn' }] as MetricTarget[] },
      }
    );
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS);
    });
    await waitFor(() => expect(mockWords).toHaveBeenCalledTimes(1));

    rerender({ targets: [{ on: 'turn' }, { on: 'run' }] });
    act(() => {
      jest.advanceTimersByTime(TARGET_PREVIEW_DEBOUNCE_MS);
    });

    await waitFor(() => expect(mockWords).toHaveBeenCalledTimes(2));
    expect(mockWords.mock.calls[1][0]).toEqual([{ on: 'run' }]);
  });
});
