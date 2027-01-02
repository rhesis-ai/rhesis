import React from 'react';
import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useTrialsToolCalls } from '../useExpectedToolCalls';

const mockGet = jest.fn(async (traceId: string) => ({
  tool_calls: [{ name: traceId }],
}));
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn(() => ({
    getTelemetryClient: () => ({ getTraceToolCalls: mockGet }),
  })),
}));
jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));

const trace = (traceId: string) => ({ traceId, projectId: 'p' });
const read = (traces: Parameters<typeof useTrialsToolCalls>[0]) => {
  const client = new QueryClient();
  return renderHook(() => useTrialsToolCalls(traces, true), {
    wrapper: ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
};

beforeEach(() => mockGet.mockClear());

it('gives the calls of every trial, in order', async () => {
  const { result } = read([trace('a'), trace('b')]);
  expect(result.current).toBeNull();
  await waitFor(() =>
    expect(result.current).toEqual([[{ name: 'a' }], [{ name: 'b' }]])
  );
});

it('asks for nothing when a trial has no trace', () => {
  const { result } = read([trace('a'), null]);
  expect(result.current).toBeNull();
  expect(mockGet).not.toHaveBeenCalled();
});
