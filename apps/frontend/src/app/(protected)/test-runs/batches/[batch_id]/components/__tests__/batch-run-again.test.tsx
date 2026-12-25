import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';
import BatchPageClient from '../BatchPageClient';

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/test-runs/batches/b1',
}));

let mockCanExecute = true;
jest.mock('@/components/common/Can', () => ({
  useCan: (capability: string) =>
    capability === 'test_run:execute' ? mockCanExecute : true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/hooks/useAccessibilityMode', () => ({
  useAccessibilityMode: () => true,
}));

const mockRunBatchAgain = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({ runBatchAgain: mockRunBatchAgain }),
  })),
}));

jest.mock('../BatchSummary', () => ({ __esModule: true, default: () => null }));
jest.mock('../BatchRunsTab', () => ({ __esModule: true, default: () => null }));
jest.mock('../BatchConfiguration', () => ({
  __esModule: true,
  default: () => null,
}));

const batch = {
  batch_id: 'b1',
  created_at: '2026-11-26T09:00:00Z',
  test_set_tag: 'nightly',
  tests_tagged: [],
  status: 'Completed',
  run_count: 1,
  runs_done: 1,
  endpoint: null,
  schedule: null,
  trigger: 'manual',
  totals: {
    total_tests: 2,
    results: 2,
    passed: 1,
    failed: 1,
    errors: 0,
    total_cost_usd: 0,
  },
  runs: [{ id: 'r1', experiment_id: 'e1' }],
  settings: { metrics: [], experiments: [] },
  previous_batch_id: null,
} as unknown as TestRunBatchDetail;

const show = (overrides: Partial<TestRunBatchDetail> = {}) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <BatchPageClient batchId="b1" initialBatch={{ ...batch, ...overrides }} />
    </QueryClientProvider>
  );

describe('BatchPageClient run again', () => {
  beforeEach(() => {
    mockCanExecute = true;
    jest.clearAllMocks();
  });

  it('starts the batch again and opens the new batch', async () => {
    mockRunBatchAgain.mockResolvedValue({ batch_id: 'b2', members: [] });
    show();

    await userEvent.click(screen.getByRole('button', { name: 'Run again' }));
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Only failed and errored tests' })
    );
    // A run of the batch used an experiment, so the versions can be picked.
    expect(screen.getByText('Parameter versions')).toBeInTheDocument();
    await userEvent.click(
      screen.getAllByRole('button', { name: 'Run again' }).at(-1) as HTMLElement
    );

    await waitFor(() =>
      expect(mockRunBatchAgain).toHaveBeenCalledWith('b1', {
        failures_only: true,
        parameter_versions: 'run',
      })
    );
    expect(mockPush).toHaveBeenCalledWith('/test-runs/batches/b2');
  });

  it('waits for a batch that is still running', async () => {
    show({ status: 'Progress' });

    const button = screen.getByRole('button', { name: 'Run again' });
    expect(button).toBeDisabled();

    // The button sits in a span so hovering still reaches the tooltip.
    await userEvent.hover(button.parentElement as HTMLElement);
    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      'This batch is still running. It can be run again once it has finished.'
    );
  });

  it('offers no Run again without the right to run tests', () => {
    mockCanExecute = false;
    show();

    expect(
      screen.queryByRole('button', { name: 'Run again' })
    ).not.toBeInTheDocument();
  });
});
