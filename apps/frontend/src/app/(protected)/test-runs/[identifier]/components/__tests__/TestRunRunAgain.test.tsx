import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import TestRunRunAgain from '../TestRunRunAgain';

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
}));

const mockRunAgain = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({ runAgain: mockRunAgain }),
  })),
}));

const run = (overrides: Partial<TestRunDetail> = {}) =>
  ({ id: 'run-1', ...overrides }) as TestRunDetail;

const show = (testRun: TestRunDetail) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TestRunRunAgain testRun={testRun} open onClose={jest.fn()} />
    </QueryClientProvider>
  );

describe('TestRunRunAgain', () => {
  beforeEach(() => jest.clearAllMocks());

  it('starts the run again with the chosen options and opens the new run', async () => {
    mockRunAgain.mockResolvedValue({ test_run_id: 'run-2' });
    show(run({ run_config: { parameter_experiment_id: 'e-1' } }));

    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Only failed and errored tests' })
    );
    await userEvent.click(
      screen.getByRole('radio', { name: 'The current ones' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Run again' }));

    await waitFor(() =>
      expect(mockPush).toHaveBeenCalledWith('/test-runs/run-2?density=detail')
    );
    expect(mockRunAgain).toHaveBeenCalledWith('run-1', {
      failures_only: true,
      parameter_versions: 'current',
    });
  });

  it('asks for no parameter versions on a run without an experiment', async () => {
    mockRunAgain.mockResolvedValue({ test_run_id: 'run-2' });
    show(run());

    expect(screen.queryByText('Parameter versions')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Run again' }));

    await waitFor(() =>
      expect(mockRunAgain).toHaveBeenCalledWith('run-1', {
        failures_only: false,
      })
    );
  });
});
