import React from 'react';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render as renderInApp } from '@/test-utils';
import '@testing-library/jest-dom';
import { ThemeProvider, createTheme } from '@mui/material/styles';
import { lightTheme } from '@/styles/theme';
import ComparisonView, {
  MetricRow,
  ResultMetrics,
  metricCounts,
} from '../ComparisonView';
import { useRunComparison } from '../../hooks/useRunComparison';
import type {
  MetricResult,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';

jest.mock('../../hooks/useRunComparison', () => ({
  useRunComparison: jest.fn(),
}));
jest.mock('../../hooks/useTestRunUsage', () => ({
  useTestRunUsage: () => null,
}));

const notApplicable = {
  score: null,
  is_successful: null,
  not_applicable: true,
  reason: 'The test has no expected response.',
} as unknown as MetricResult;

describe('metricCounts', () => {
  it('leaves not applicable metrics out of passed and total', () => {
    const counts = metricCounts({
      Relevance: { is_successful: true } as MetricResult,
      Tone: { is_successful: false } as MetricResult,
      'Exact Match': notApplicable,
    });

    expect(counts).toEqual({ passed: 1, total: 2 });
  });

  it('counts nothing when there are no metrics', () => {
    expect(metricCounts(undefined)).toEqual({ passed: 0, total: 0 });
  });
});

describe('MetricRow', () => {
  it('shows a not applicable metric as such, with its reason', () => {
    render(
      <ThemeProvider theme={createTheme()}>
        <MetricRow metricName="Exact Match" result={notApplicable} />
      </ThemeProvider>
    );

    expect(screen.getByLabelText('Not applicable')).toBeInTheDocument();
    expect(
      screen.getByText('Not applicable: The test has no expected response.')
    ).toBeInTheDocument();
  });
});

describe('ResultMetrics', () => {
  it("shows every metric of the result under its test's requirement", () => {
    const passed = { is_successful: true, reason: 'ok' } as MetricResult;
    const result = {
      test: { requirement: { name: 'Refunds once' } },
      test_metrics: { metrics: { 'One refund': passed, Polite: passed } },
    } as unknown as TestResultDetail;
    render(
      <ThemeProvider theme={lightTheme}>
        <ResultMetrics result={result} />
      </ThemeProvider>
    );

    expect(screen.getByText('Refunds once')).toBeInTheDocument();
    expect(screen.getByText('2/2')).toBeInTheDocument();
    expect(screen.getByText('One refund')).toBeInTheDocument();
    expect(screen.getByText('Polite')).toBeInTheDocument();
  });
});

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
    return renderInApp(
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

  it('names the details after the test', async () => {
    show({ verdict: 'better' }, async () => [answer('then')], [answer('now')]);
    await userEvent.click(
      await screen.findByRole('button', { name: 'Open details' })
    );
    const details = screen.getByRole('dialog', { name: 'No prompt available' });
    expect(details).toHaveTextContent('then');
    expect(details).toHaveTextContent('now');
  });
});
