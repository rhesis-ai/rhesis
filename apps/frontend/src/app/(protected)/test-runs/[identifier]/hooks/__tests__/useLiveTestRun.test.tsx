import React from 'react';
import { renderHook, waitFor, act } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { testRunKeys } from '@/constants/query-keys';
import { useLiveTestRun } from '../useLiveTestRun';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';

const mockGetTestRun = jest.fn();
const mockConnection = { isConnected: false };
const handlers: Array<(msg: { channel?: string; payload?: unknown }) => void> =
  [];

jest.mock('@/contexts/WebSocketContext', () => ({
  useWebSocketContext: () => ({
    isConnected: mockConnection.isConnected,
    subscribe: (_type: string, handler: (msg: unknown) => void) => {
      handlers.push(handler);
      return () => handlers.splice(handlers.indexOf(handler), 1);
    },
    subscribeToChannel: jest.fn(),
    unsubscribeFromChannel: jest.fn(),
  }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({
      getTestRun: mockGetTestRun,
    }),
  })),
}));

function makeTestRun(overrides: Partial<TestRunDetail> = {}): TestRunDetail {
  return {
    id: 'run-1',
    name: 'Test Run 1',
    status: { name: 'Progress' },
    attributes: {},
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  } as TestRunDetail;
}

describe('useLiveTestRun', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockConnection.isConnected = false;
    handlers.length = 0;
  });

  it('renders the server-fetched testRun immediately, with no extra fetch', () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const initial = makeTestRun();
    const { result } = renderHook(() => useLiveTestRun('run-1', initial), {
      wrapper,
    });

    expect(result.current).toBe(initial);
    expect(mockGetTestRun).not.toHaveBeenCalled();
  });

  it('reflects a status transition once the query refetches', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const initial = makeTestRun({
      status: {
        id: '00000000-0000-0000-0000-000000000001',
        name: 'Progress',
      },
    });
    mockGetTestRun.mockResolvedValue(
      makeTestRun({
        status: {
          id: '00000000-0000-0000-0000-000000000002',
          name: 'Completed',
        },
      })
    );

    const { result } = renderHook(() => useLiveTestRun('run-1', initial), {
      wrapper,
    });

    expect(result.current.status?.name).toBe('Progress');

    // Bypass the interval's own timing (fake timers and react-query's
    // internal scheduler don't play well together) and trigger the same
    // refetch path a poll or a WebSocket-driven invalidation would.
    await act(async () => {
      await queryClient.invalidateQueries({
        queryKey: testRunKeys.detail('run-1'),
      });
    });

    await waitFor(() => expect(result.current.status?.name).toBe('Completed'));
  });

  it('reads the run on the tick of its last test, not on every tick', async () => {
    mockConnection.isConnected = true;
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    mockGetTestRun.mockResolvedValue(
      makeTestRun({
        status: {
          id: '00000000-0000-0000-0000-000000000002',
          name: 'Completed',
        },
        project_id: 'p-1',
      })
    );
    const { result } = renderHook(
      () => useLiveTestRun('run-1', makeTestRun({ project_id: 'p-1' })),
      { wrapper }
    );
    const tick = (completed: number) =>
      act(async () => {
        handlers.forEach(handler =>
          handler({
            channel: 'test_run:run-1',
            payload: { completed, total: 3 },
          })
        );
      });

    await tick(1);
    await tick(2);
    expect(mockGetTestRun).not.toHaveBeenCalled();

    await tick(3);
    await waitFor(() => expect(result.current.status?.name).toBe('Completed'));
    expect(mockGetTestRun).toHaveBeenCalledTimes(1);
  });
});
