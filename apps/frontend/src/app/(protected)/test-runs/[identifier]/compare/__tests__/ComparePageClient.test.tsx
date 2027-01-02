import React from 'react';
import userEvent from '@testing-library/user-event';
import { render, screen, waitFor } from '@/test-utils';
import '@testing-library/jest-dom';
import { NotificationProvider } from '@/components/common/NotificationContext';
import ComparePageClient from '../ComparePageClient';

const getTestResults = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn(() => ({
    getTestResultsClient: () => ({ getTestResults }),
  })),
}));
jest.mock('next/navigation', () => ({
  ...jest.requireActual('next/navigation'),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
jest.mock('../../hooks/useRunComparison', () => ({
  useRunComparison: () => ({ comparison: { verdict: 'better' } }),
}));
jest.mock('../../hooks/useTestRunUsage', () => ({
  useTestRunUsage: () => null,
}));

const run = (id: string) => ({ id, name: id, created_at: '2027-01-01' });
const open = (baseline: string) => {
  window.history.replaceState(null, '', `?baseline=${baseline}`);
  return page(baseline);
};
const page = (fromServer: string) =>
  render(
    <NotificationProvider>
      <ComparePageClient
        currentTestRun={run('now')}
        currentTestResults={[]}
        availableTestRuns={[run('newest'), run('older')]}
        prompts={{}}
        initialBaselineId={fromServer}
      />
    </NotificationProvider>
  );
const baseline = () => screen.getByRole('combobox', { name: 'Baseline' });

describe('ComparePageClient', () => {
  beforeEach(() =>
    getTestResults.mockResolvedValue({
      data: [],
      pagination: { totalCount: 0 },
    })
  );

  it('keeps the picked baseline when the browser goes back to the page', async () => {
    const view = open('newest');
    await userEvent.click(baseline());
    await userEvent.click(screen.getByRole('option', { name: /older/ }));
    view.unmount();
    page('newest');
    expect(baseline()).toHaveTextContent('older');
    expect(window.location.search).toBe('?baseline=older');
  });

  it('opens with the run before this one, not with a newer one', () => {
    window.history.replaceState(null, '', '?');
    render(
      <NotificationProvider>
        <ComparePageClient
          currentTestRun={run('now')}
          currentTestResults={[]}
          availableTestRuns={[run('newer'), run('before'), run('long ago')]}
          prompts={{}}
          runBeforeId="before"
        />
      </NotificationProvider>
    );
    expect(baseline()).toHaveTextContent('before');
  });

  it('says so when the linked baseline is gone', async () => {
    open('deleted');
    expect(
      await screen.findByText(/linked baseline is not available/)
    ).toBeInTheDocument();
    expect(baseline()).toHaveTextContent('newest');
    await waitFor(() =>
      expect(window.location.search).toBe('?baseline=newest')
    );
    expect(
      screen.getAllByText(/linked baseline is not available/)
    ).toHaveLength(1);
  });
});
