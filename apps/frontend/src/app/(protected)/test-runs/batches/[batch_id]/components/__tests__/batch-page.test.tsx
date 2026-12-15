import { render, screen, within } from '@testing-library/react';
import type {
  BatchTotals,
  TestRunBatchRun,
  TestRunBatchSummary,
} from '@/utils/api-client/interfaces/test-run-batch';
import { pairRuns } from '@/utils/test-run-batch-compare';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import BatchKpis from '../BatchKpis';
import BatchSummary from '../BatchSummary';
import BatchRunsTab from '../BatchRunsTab';
import BatchRunsTable from '../BatchRunsTable';

const totals = (
  passed: number,
  failed: number,
  extra: Partial<BatchTotals> = {}
): BatchTotals => ({
  total_tests: passed + failed,
  results: passed + failed,
  passed,
  failed,
  errors: 0,
  total_cost_usd: 0,
  ...extra,
});

const run = (id: string, setId: string, t: BatchTotals): TestRunBatchRun => ({
  id,
  name: `Run ${id}`,
  status: 'Completed',
  test_set: { id: setId, name: `Set ${setId}` },
  experiment_id: null,
  version: null,
  started_at: null,
  completed_at: null,
  totals: t,
});

const summary = (
  overrides: Partial<TestRunBatchSummary> = {}
): TestRunBatchSummary => ({
  batch_id: 'b2',
  created_at: '2026-11-26T09:00:00Z',
  test_set_tag: 'nightly',
  tests_tagged: [],
  status: 'Progress',
  test_sets: [],
  run_count: 3,
  runs_done: 2,
  endpoint: null,
  schedule: null,
  trigger: 'manual',
  totals: totals(6, 2, { errors: 1, results: 9, total_tests: 12 }),
  ...overrides,
});

const mockListBatches = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({
      listBatches: mockListBatches,
      getBatch: jest.fn().mockResolvedValue(null),
      // No tests staged, so the progress strips render nothing here; they
      // have their own suite.
      getVerdictMatrix: jest.fn().mockResolvedValue({
        test_status: '',
        is_terminal: true,
        version: 1,
        project_id: null,
        requirements: [],
        rows: [],
        test_started_ds: null,
        test_generated_ds: null,
        test_resolved_ds: null,
        elapsed_ds: null,
      }),
    }),
  })),
}));

jest.mock('@/contexts/WebSocketContext', () => ({
  useWebSocketContext: () => ({
    isConnected: false,
    subscribe: () => () => {},
    subscribeToChannel: jest.fn(),
    unsubscribeFromChannel: jest.fn(),
  }),
}));

describe('BatchSummary comparison', () => {
  const detail = (overrides = {}) => ({
    ...summary(),
    runs: [run('r1', 's1', totals(3, 1))],
    settings: { metrics: [], experiments: [] },
    previous_batch_id: null,
    ...overrides,
  });

  const show = (batch: ReturnType<typeof detail>) =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <BatchSummary batch={batch as never} />
      </QueryClientProvider>
    );

  it('leaves out "Compare with" when the tag has no earlier batch', async () => {
    mockListBatches.mockResolvedValue([]);
    show(detail());

    await screen.findByText(/runs in this batch/i);
    // A control whose only entry is "None" is a control that does nothing.
    expect(screen.queryByLabelText(/compare with/i)).not.toBeInTheDocument();
  });

  it('offers "Compare with" once an earlier batch exists', async () => {
    mockListBatches.mockResolvedValue([
      summary({ batch_id: 'b1', created_at: '2026-11-25T09:00:00Z' }),
    ]);
    show(detail());

    expect(await screen.findByLabelText(/compare with/i)).toBeInTheDocument();
  });
});

describe('BatchKpis', () => {
  it('shows the numbers from the totals', () => {
    render(<BatchKpis batch={summary()} />);
    // 6 passed of 9: the error counts as failed.
    expect(screen.getByText('66.7')).toBeInTheDocument();
    expect(screen.getByText('/ 9')).toBeInTheDocument();
    expect(
      screen.getByText('9 of 12 results in · 1 error')
    ).toBeInTheDocument();
    expect(screen.getByText('/ 3')).toBeInTheDocument();
  });

  it('shows the change against the baseline batch', () => {
    render(
      <BatchKpis
        batch={summary()}
        baseline={{
          batch: summary({ batch_id: 'b1', totals: totals(1, 1) }),
          label: 'Monday',
        }}
      />
    );
    expect(screen.getByText('+16.7 pts')).toBeInTheDocument();
    expect(screen.getByText(/vs Monday/)).toBeInTheDocument();
  });
});

describe('BatchRunsTable', () => {
  it('links each run to its page', () => {
    const runs = [run('r1', 'A', totals(1, 0))];
    render(
      <BatchRunsTable comparison={pairRuns(runs, null)} totals={totals(1, 0)} />
    );
    expect(screen.getByRole('link', { name: 'Set A' })).toHaveAttribute(
      'href',
      '/test-runs/r1'
    );
  });

  it('shows per-run changes and links paired runs to the compare page', () => {
    const runs = [run('r2', 'A', totals(3, 1)), run('r3', 'C', totals(1, 0))];
    const baseline = [
      run('r1', 'A', totals(1, 1)),
      run('r0', 'B', totals(1, 0)),
    ];
    render(
      <BatchRunsTable
        comparison={pairRuns(runs, baseline)}
        totals={totals(4, 1)}
        baseline={{ label: 'Monday', totals: totals(2, 1) }}
      />
    );
    expect(screen.getByText('vs Monday')).toBeInTheDocument();
    const rowA = screen.getByRole('link', { name: 'Set A' }).closest('tr');
    expect(rowA).not.toBeNull();
    const a = within(rowA as HTMLElement);
    expect(a.getByText('+25.0 pts')).toBeInTheDocument();
    expect(a.getByRole('link', { name: 'Compare Set A runs' })).toHaveAttribute(
      'href',
      '/test-runs/r2/compare?baseline=r1'
    );
    expect(screen.getByText('Not in the other batch')).toBeInTheDocument();
    expect(screen.getByText('Not in this batch')).toBeInTheDocument();
  });
});

describe('BatchRunsTab', () => {
  it('links each run by name', () => {
    render(<BatchRunsTab runs={[run('r1', 'A', totals(1, 1))]} />);
    expect(screen.getByRole('link', { name: 'Run r1' })).toHaveAttribute(
      'href',
      '/test-runs/r1'
    );
    expect(screen.getByText('50.0%')).toBeInTheDocument();
  });
});
