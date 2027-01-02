import React from 'react';
import { act, render, screen, waitForElementToBeRemoved } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import ComparisonView from '../ComparisonView';
import { useRunComparison } from '../../hooks/useRunComparison';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

jest.mock('../../hooks/useRunComparison', () => ({
  useRunComparison: jest.fn(),
}));
jest.mock('../../hooks/useTestRunUsage', () => ({
  useTestRunUsage: () => null,
}));

describe('ComparisonView', () => {
  const run = (id: string) => ({ id, name: id, created_at: '2027-01-01' });
  const explanation = {
    differences: [
      { what: '`find` was not called', failing: '6 of 6', passing: '0 of 6' },
    ],
  };
  const show = (
    comparison: unknown,
    onLoadBaseline: (id: string) => Promise<TestResultDetail[]> = loadNothing,
    currentTestResults: TestResultDetail[] = []
  ) => {
    jest.mocked(useRunComparison).mockReturnValue({
      comparison,
      explain: jest.fn(),
      explaining: false,
    } as ReturnType<typeof useRunComparison>);
    return render(
      <ComparisonView
        currentTestRun={run('now')}
        currentTestResults={currentTestResults}
        availableTestRuns={[run('before'), run('older')]}
        initialBaselineId="before"
        onLoadBaseline={onLoadBaseline}
        prompts={{}}
      />
    );
  };
  const loadNothing = async () => [];
  const tabs = () => screen.getAllByRole('tab').map(tab => tab.textContent);

  it('opens with what changed and links back to the run', async () => {
    show({ verdict: 'worse', explanation });
    expect(await screen.findByText('find was not called')).toBeInTheDocument();
    expect(tabs()).toEqual(['What changed', 'Tests', 'Run details']);
    expect(screen.getByRole('link', { name: 'now' })).toHaveAttribute(
      'href',
      '/test-runs/now'
    );
  });

  it('opens with the tests when there is nothing to explain', async () => {
    show({ verdict: 'better' });
    expect(await screen.findByText('Better')).toBeInTheDocument();
    expect(tabs()).toEqual(['Tests', 'Run details']);
  });

  it('draws placeholders until the verdict arrives', () => {
    show(undefined);
    expect(screen.queryByText('No tests found.')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'now compared with'
    );
  });

  it('puts the picked baseline in the address', async () => {
    show({ verdict: 'better' });
    await userEvent.click(screen.getByRole('combobox', { name: 'Baseline' }));
    await userEvent.click(screen.getByRole('option', { name: /older/ }));
    expect(window.location.search).toBe('?baseline=older');
  });

  const answer = (output: string) =>
    ({
      id: output,
      test_id: 't',
      execution: 'ok',
      verdict: 'pass',
      test_output: { output },
    }) as unknown as TestResultDetail;
  const pick = async (name: RegExp) => {
    await userEvent.click(screen.getByRole('combobox', { name: 'Baseline' }));
    await userEvent.click(screen.getByRole('option', { name }));
  };

  it('never shows the replies of a baseline that arrives late', async () => {
    const answers: Record<string, (r: TestResultDetail[]) => void> = {};
    const load = (id: string) =>
      new Promise<TestResultDetail[]>(resolve => (answers[id] = resolve));
    show({ verdict: 'better' }, load, [answer('now')]);
    await pick(/older/);
    await act(async () => answers.older([answer('from older')]));
    await act(async () => answers.before([answer('from before')]));
    expect(await screen.findByText('from older')).toBeInTheDocument();
    expect(screen.queryByText('from before')).not.toBeInTheDocument();
  });

  it('offers to try again when the baseline does not load', async () => {
    const load = jest
      .fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue([answer('back again')]);
    show({ verdict: 'better' }, load, [answer('now')]);
    await userEvent.click(
      await screen.findByRole('button', { name: 'Try again' })
    );
    expect(await screen.findByText('back again')).toBeInTheDocument();
  });

  it('opens an example on the try it names', async () => {
    const differences = [{ ...explanation.differences[0], example: 'now-2' }];
    const tries = ['now-1', 'now-2', 'now-3'].map(
      (id, repeat_index) =>
        ({ ...answer(id), id, repeat_index }) as TestResultDetail
    );
    show(
      { verdict: 'worse', explanation: { differences } },
      async () => [answer('then')],
      tries
    );
    await userEvent.click(
      await screen.findByRole('button', { name: /^Show an example/ })
    );
    expect(
      screen.getByRole('tab', { name: /Try 2/, selected: true })
    ).toBeInTheDocument();
  });

  it('opens the details of a test', async () => {
    show({ verdict: 'better' }, async () => [answer('then')], [answer('now')]);
    await userEvent.click(
      await screen.findByRole('button', { name: 'Open details' })
    );
    const details = screen.getByRole('dialog', { name: 'Test details' });
    expect(details).toHaveTextContent('No prompt available');
    expect(details).toHaveTextContent('then');
    expect(details).toHaveTextContent('now');

    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    await waitForElementToBeRemoved(details);
  });
});
