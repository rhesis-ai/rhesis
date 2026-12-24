import React from 'react';
import { render, renderHook, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { VerdictMatrix } from '@/utils/api-client/interfaces/test-run';
import type {
  BatchTotals,
  TestRunBatchDetail,
  TestRunBatchRun,
} from '@/utils/api-client/interfaces/test-run-batch';

jest.mock('@/hooks/useAccessibilityMode', () => ({
  useAccessibilityMode: () => false,
}));

type Handler = (message: { channel?: string | null }) => void;
let mockIsConnected = false;
const handlers = new Map<string, Set<Handler>>();
const mockSubscribeToChannel = jest.fn();
const mockUnsubscribeFromChannel = jest.fn();

/** Deliver an event the way the socket would. */
const emit = (type: string, message: { channel?: string | null }) => {
  for (const handler of handlers.get(type) ?? []) handler(message);
};

jest.mock('@/contexts/WebSocketContext', () => ({
  useWebSocketContext: () => ({
    isConnected: mockIsConnected,
    subscribe: (type: string, handler: Handler) => {
      const set = handlers.get(type) ?? new Set<Handler>();
      set.add(handler);
      handlers.set(type, set);
      return () => set.delete(handler);
    },
    subscribeToChannel: mockSubscribeToChannel,
    unsubscribeFromChannel: mockUnsubscribeFromChannel,
  }),
}));

const mockGetVerdictMatrix = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({ getVerdictMatrix: mockGetVerdictMatrix }),
  })),
}));

import { useBatchProgress } from '../../hooks/useBatchProgress';
import BatchProgress from '../BatchProgress';

function wrapper({ children }: { children: React.ReactNode }) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}

const noTotals: BatchTotals = {
  total_tests: 0,
  results: 0,
  passed: 0,
  failed: 0,
  errors: 0,
  total_cost_usd: 0,
};

const run = (
  id: string,
  setName: string,
  startedAt: string | null
): TestRunBatchRun => ({
  id,
  name: `Run ${id}`,
  status: 'Completed',
  test_set: { id: `set-${id}`, name: setName },
  experiment_id: null,
  version: null,
  started_at: startedAt,
  completed_at: null,
  totals: noTotals,
});

const batchOf = (runs: TestRunBatchRun[], status = 'Completed') =>
  ({
    batch_id: 'b1',
    created_at: '2026-12-02T10:00:00Z',
    test_set_tag: 'pre-release',
    tests_tagged: [],
    status,
    test_sets: [],
    run_count: runs.length,
    runs_done: runs.length,
    endpoint: null,
    schedule: null,
    trigger: 'manual',
    totals: noTotals,
    runs,
    settings: { metrics: [], experiments: [] },
    previous_batch_id: null,
  }) as unknown as TestRunBatchDetail;

/** Two tests, both passing, each taking one second from the run's own start. */
const matrix = (runId: string, isTerminal = true): VerdictMatrix =>
  ({
    test_run_id: runId,
    project_id: 'p1',
    status: isTerminal ? 'completed' : 'progress',
    is_terminal: isTerminal,
    // The server never sets this, so a grid turning terminal changes nothing
    // about it. The strips have to read the grid itself.
    version: 0,
    test_ids: null,
    test_status: 'PP',
    test_started_ds: [0, 10],
    test_generated_ds: [5, 15],
    test_resolved_ds: [10, 20],
    elapsed_ds: 20,
    requirements: [],
    rows: [
      {
        requirement_id: null,
        metric_key: 'm1',
        metric_name: 'Metric one',
        metric_id: null,
        ambiguous: false,
        verdicts: 'PP',
        overrides: '00',
        passed: 2,
        failed: 0,
        pending: 0,
      },
    ],
    kpis: {
      pass_rate: 1,
      tests_executed: 2,
      tests_total: 2,
      verdicts_resolved: 2,
      verdicts_planned: 2,
      failures: 0,
      annotations_count: 0,
    },
  }) as VerdictMatrix;

beforeEach(() => {
  mockGetVerdictMatrix.mockReset();
  mockSubscribeToChannel.mockReset();
  mockUnsubscribeFromChannel.mockReset();
  handlers.clear();
  mockIsConnected = false;
});

describe('useBatchProgress', () => {
  it('gives every run its own strip, labelled by test set', async () => {
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id))
    );
    const batch = batchOf([
      run('r1', 'Safety checks', '2026-12-02T10:00:00Z'),
      run('r2', 'Billing rules', '2026-12-02T10:00:00Z'),
    ]);

    const { result } = renderHook(() => useBatchProgress(batch), { wrapper });

    await waitFor(() => expect(result.current.runs[0].total).toBe(2));
    expect(result.current.runs.map(r => r.label)).toEqual([
      'Safety checks',
      'Billing rules',
    ]);
    // ?columns=none: the strips join timing to verdicts by position, so the
    // id array never has to ride along on a poll.
    expect(mockGetVerdictMatrix).toHaveBeenCalledWith('r1', 'none');
  });

  it('shifts a run that started later onto the batch clock', async () => {
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id))
    );
    const batch = batchOf([
      run('r1', 'Safety checks', '2026-12-02T10:00:00Z'),
      // Picked up by a worker five seconds after the first.
      run('r2', 'Billing rules', '2026-12-02T10:00:05Z'),
    ]);

    const { result } = renderHook(() => useBatchProgress(batch), { wrapper });
    await waitFor(() => expect(result.current.runs[1].total).toBe(2));

    const [first, second] = result.current.runs;
    // One second into the batch the first run's first test has resolved and
    // its second is generating, while the second run has not started.
    expect(first.cellsAt(1)).toEqual(['passed', 'generating']);
    expect(second.cellsAt(1)).toEqual(['pending', 'pending']);
    // Six seconds in, the second run is where the first was at one second.
    expect(second.cellsAt(6)).toEqual(['passed', 'generating']);

    // The batch runs until the last run's last test, offset included.
    expect(result.current.runDuration).toBeCloseTo(7);
    expect(result.current.active).toBe(false);
  });

  it('keeps the clock running until every run is terminal', async () => {
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id, id === 'r1'))
    );
    const batch = batchOf(
      [
        run('r1', 'Safety checks', '2026-12-02T10:00:00Z'),
        run('r2', 'Billing rules', '2026-12-02T10:00:00Z'),
      ],
      'Progress'
    );

    const { result } = renderHook(() => useBatchProgress(batch), { wrapper });
    await waitFor(() => expect(result.current.runs[1].total).toBe(2));

    expect(result.current.active).toBe(true);
    expect(result.current.runDuration).toBeNull();
    expect(result.current.serverElapsed).toBeCloseTo(2);
  });

  it('settles when the last grid turns terminal after the batch has', async () => {
    // The batch reads as finished a beat before the grid of its last run
    // does: they are read apart. Nothing is polled once the batch reads as
    // finished, so that grid arriving terminal is the last thing that can
    // settle the strips.
    mockIsConnected = true;
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id, false))
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const live = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    const runs = [
      run('r1', 'Safety checks', '2026-12-02T10:00:00Z'),
      run('r2', 'Billing rules', '2026-12-02T10:00:00Z'),
    ];

    const { result, rerender } = renderHook(
      ({ batch }: { batch: TestRunBatchDetail }) => useBatchProgress(batch),
      { wrapper: live, initialProps: { batch: batchOf(runs, 'Progress') } }
    );
    await waitFor(() => expect(result.current.runs[1].total).toBe(2));
    expect(result.current.active).toBe(true);

    // The batch finishes while the grids still read as running.
    rerender({ batch: batchOf(runs, 'Completed') });
    expect(result.current.active).toBe(true);

    // Then each run's own last tick brings its grid in, terminal.
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id, true))
    );
    emit('test_run.progressed', { channel: 'test_run:r1' });
    emit('test_run.progressed', { channel: 'test_run:r2' });

    await waitFor(() => expect(result.current.active).toBe(false));
    expect(result.current.runDuration).toBeCloseTo(2);
  });
});

describe('BatchProgress', () => {
  it('shows one strip per run, each with its own count', async () => {
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id))
    );
    const batch = batchOf([
      run('r1', 'Safety checks', '2026-12-02T10:00:00Z'),
      run('r2', 'Billing rules', '2026-12-02T10:00:00Z'),
    ]);

    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <BatchProgress batch={batch} />
      </QueryClientProvider>
    );

    const strips = await screen.findAllByRole('img');
    expect(strips).toHaveLength(2);
    expect(strips[0]).toHaveAccessibleName(
      /Safety checks: 2 of 2 tests passed/
    );
    expect(strips[1]).toHaveAccessibleName(
      /Billing rules: 2 of 2 tests passed/
    );
    expect(screen.getAllByText('2/2 done')).toHaveLength(2);
  });

  it('stays hidden until the grids have loaded', () => {
    mockGetVerdictMatrix.mockReturnValue(new Promise(() => {}));
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <BatchProgress batch={batchOf([run('r1', 'Safety checks', null)])} />
      </QueryClientProvider>
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe('useBatchProgress live updates', () => {
  const twoRuns = () =>
    batchOf(
      [
        run('r1', 'Safety checks', '2026-12-02T10:00:00Z'),
        run('r2', 'Billing rules', '2026-12-02T10:00:00Z'),
      ],
      'Progress'
    );

  it('joins each run’s channel and refreshes the run and the batch on a tick', async () => {
    mockIsConnected = true;
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id, false))
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const invalidate = jest.spyOn(queryClient, 'invalidateQueries');
    const { result } = renderHook(() => useBatchProgress(twoRuns()), {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={queryClient}>
          {children}
        </QueryClientProvider>
      ),
    });

    await waitFor(() => expect(result.current.runs[1].total).toBe(2));
    await waitFor(() =>
      expect(mockSubscribeToChannel).toHaveBeenCalledWith('test_run:r1', 'p1')
    );
    expect(mockSubscribeToChannel).toHaveBeenCalledWith('test_run:r2', 'p1');

    invalidate.mockClear();
    emit('test_run.progressed', { channel: 'test_run:r2' });

    // The grid that moved and the batch behind the KPI cards and the runs
    // table, so nothing on the page is a beat behind anything else.
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ['test-run-batches', 'run-matrix', 'r2'],
    });
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: ['test-run-batches', 'detail', 'b1'],
    });
  });

  it('ignores a tick for a run outside this batch', async () => {
    mockIsConnected = true;
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(matrix(id, false))
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { result } = renderHook(() => useBatchProgress(twoRuns()), {
      wrapper: ({ children }: { children: React.ReactNode }) => (
        <QueryClientProvider client={queryClient}>
          {children}
        </QueryClientProvider>
      ),
    });
    await waitFor(() => expect(result.current.runs[1].total).toBe(2));

    const invalidate = jest.spyOn(queryClient, 'invalidateQueries');
    emit('test_run.progressed', { channel: 'test_run:somewhere-else' });
    expect(invalidate).not.toHaveBeenCalled();
  });
});

/** Two tests, the first resolved and the second still being judged. */
const halfDone = (runId: string): VerdictMatrix =>
  ({
    ...matrix(runId, false),
    test_status: 'P.',
    test_resolved_ds: [10, null],
    elapsed_ds: 50,
    rows: [
      {
        requirement_id: null,
        metric_key: 'm1',
        metric_name: 'Metric one',
        metric_id: null,
        ambiguous: false,
        verdicts: 'P.',
        overrides: '00',
        passed: 1,
        failed: 0,
        pending: 1,
      },
    ],
  }) as VerdictMatrix;

describe('BatchProgress as a run advances', () => {
  it('moves the count on when a tick brings new results', async () => {
    mockIsConnected = true;
    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve(halfDone(id))
    );

    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <BatchProgress
          batch={batchOf(
            [run('r1', 'Safety checks', '2026-12-02T10:00:00Z')],
            'Progress'
          )}
        />
      </QueryClientProvider>
    );

    expect(await screen.findByText('1/2 done')).toBeInTheDocument();

    mockGetVerdictMatrix.mockImplementation((id: string) =>
      Promise.resolve({ ...matrix(id), version: 2 })
    );
    emit('test_run.progressed', { channel: 'test_run:r1' });

    expect(await screen.findByText('2/2 done')).toBeInTheDocument();
  });
});
