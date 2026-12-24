import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
}));

const mockShow = jest.fn();
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

jest.mock('@/hooks/useQuotaGate', () => ({
  useQuotaErrorHandler: () => () => null,
}));

const mockRerunBatch = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestRunsClient: () => ({ rerunBatch: mockRerunBatch }),
  })),
}));

import RerunBatchFab from '../RerunBatchFab';

const batch = (overrides: Partial<TestRunBatchDetail> = {}) =>
  ({
    batch_id: 'b1',
    created_at: '2026-12-02T10:00:00Z',
    test_set_tag: null,
    tests_tagged: [],
    status: 'Completed',
    test_sets: [
      { id: 's1', name: 'Safety checks' },
      { id: 's2', name: 'Billing rules' },
    ],
    run_count: 2,
    runs_done: 2,
    endpoint: { id: 'e1', name: 'Support bot' },
    schedule: null,
    trigger: 'manual',
    runs: [],
    settings: { metrics: [], experiments: [] },
    previous_batch_id: null,
    ...overrides,
  }) as unknown as TestRunBatchDetail;

beforeEach(() => {
  mockRerunBatch.mockReset();
  mockPush.mockReset();
  mockShow.mockReset();
});

const openTheDialog = async () => {
  const user = userEvent.setup();
  await user.click(
    screen.getByRole('button', { name: 'Run this batch again' })
  );
  return user;
};

describe('RerunBatchFab', () => {
  it('says what will run again, and runs nothing until asked', async () => {
    const { baseElement } = render(<RerunBatchFab batch={batch()} />);
    const user = await openTheDialog();

    expect(screen.getByText(/2 test sets on Support bot/)).toBeInTheDocument();
    // A bare component has no page landmarks to sit in.
    expect(
      await axe(baseElement, { rules: { region: { enabled: false } } })
    ).toHaveNoViolations();

    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(mockRerunBatch).not.toHaveBeenCalled();
  });

  it('waits for a batch that is still running', async () => {
    render(<RerunBatchFab batch={batch({ status: 'Progress' })} />);

    const button = screen.getByRole('button', { name: 'Run this batch again' });
    expect(button).toBeDisabled();

    // The FAB sits in a span so hovering still reaches the tooltip.
    await userEvent.setup().hover(button.parentElement as HTMLElement);
    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      'This batch is still running. It can be run again once it has finished.'
    );
  });

  it('starts one batch, with no second way in while it is starting', async () => {
    let release: (value: unknown) => void = () => {};
    mockRerunBatch.mockReturnValue(
      new Promise(resolve => {
        release = resolve;
      })
    );
    render(<RerunBatchFab batch={batch()} />);
    const user = await openTheDialog();

    await user.click(screen.getByRole('button', { name: 'Run again' }));
    expect(screen.getByRole('button', { name: 'Run again' })).toBeDisabled();
    // The dialog holds the screen until the request answers, so the FAB
    // behind it cannot be reached to ask a second time.
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    release({ batch_id: 'b2', members: [{ test_run_id: 'r1' }] });
    await waitFor(() => expect(mockPush).toHaveBeenCalled());
    expect(mockRerunBatch).toHaveBeenCalledTimes(1);
  });

  it('stays open when clicked away from while it is starting', async () => {
    let release: (value: unknown) => void = () => {};
    mockRerunBatch.mockReturnValue(
      new Promise(resolve => {
        release = resolve;
      })
    );
    const { baseElement } = render(<RerunBatchFab batch={batch()} />);
    const user = await openTheDialog();

    await user.click(screen.getByRole('button', { name: 'Run again' }));
    const backdrop = baseElement.querySelector('.MuiBackdrop-root');
    if (!backdrop) throw new Error('the dialog has no backdrop to click');
    await user.click(backdrop);

    // A closing dialog leaves the DOM only once its exit transition ends, so
    // wait that window out before taking the dialog's presence as proof.
    await new Promise(resolve => setTimeout(resolve, 500));
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    release({ batch_id: 'b2', members: [{ test_run_id: 'r1' }] });
    await waitFor(() => expect(mockPush).toHaveBeenCalled());
  });

  it('says a tag runs the sets carrying it now', async () => {
    render(<RerunBatchFab batch={batch({ test_set_tag: 'nightly' })} />);
    await openTheDialog();

    expect(
      screen.getByText(
        /every test set tagged nightly on Support bot, as it stands now/
      )
    ).toBeInTheDocument();
  });

  it('opens the batch it started', async () => {
    mockRerunBatch.mockResolvedValue({
      batch_id: 'b2',
      members: [{ test_run_id: 'r1' }, { test_run_id: 'r2' }],
    });
    render(<RerunBatchFab batch={batch()} />);
    const user = await openTheDialog();

    await user.click(screen.getByRole('button', { name: 'Run again' }));

    await waitFor(() =>
      expect(mockPush).toHaveBeenCalledWith('/test-runs/batches/b2')
    );
    expect(mockRerunBatch).toHaveBeenCalledWith('b1');
    expect(mockShow).toHaveBeenCalledWith(
      'Queued 2 test runs',
      expect.anything()
    );
  });

  it('opens the one run a tag left, when it is no longer a batch', async () => {
    mockRerunBatch.mockResolvedValue({
      batch_id: null,
      members: [{ test_run_id: 'r1' }],
    });
    render(<RerunBatchFab batch={batch({ test_set_tag: 'nightly' })} />);
    const user = await openTheDialog();

    await user.click(screen.getByRole('button', { name: 'Run again' }));

    await waitFor(() => expect(mockPush).toHaveBeenCalledWith('/test-runs/r1'));
  });

  it('says so when the batch could not be started again', async () => {
    mockRerunBatch.mockRejectedValue(new Error('No job slots left'));
    render(<RerunBatchFab batch={batch()} />);
    const user = await openTheDialog();

    await user.click(screen.getByRole('button', { name: 'Run again' }));

    await waitFor(() =>
      expect(mockShow).toHaveBeenCalledWith(
        expect.stringContaining('No job slots left'),
        { severity: 'error' }
      )
    );
    expect(mockPush).not.toHaveBeenCalled();
  });
});
