import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { useMediaQuery } from '@mui/material';
import ComparisonTests from '../ComparisonTests';
import type { ComparisonTest, TestChange } from '../comparison-tests';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

jest.mock('@mui/material', () => ({
  ...jest.requireActual('@mui/material'),
  useMediaQuery: jest.fn(() => false),
}));

const result = (
  prompt: string,
  reply: string,
  reason?: string,
  execution = 'ok'
) =>
  ({
    prompt,
    execution,
    verdict: reason ? 'fail' : 'pass',
    test_output: { output: reply },
    test_metrics: {
      metrics: reason ? { Price: { is_successful: false, reason } } : {},
    },
  }) as unknown as TestResultDetail;

const test_ = (prompt: string, change?: TestChange): ComparisonTest => ({
  id: prompt,
  change,
  baseline: change && result(prompt, `old ${prompt}`),
  baselineRuns: change && {
    passed: change === 'improved' ? 0 : 3,
    total: 3,
    other: 0,
  },
  current: result(
    prompt,
    `new ${prompt}`,
    change === 'regressed' ? 'No price given' : undefined
  ),
  currentResults: [],
  baselineResults: [],
  currentRuns: { passed: change === 'regressed' ? 0 : 3, total: 3, other: 0 },
});

const show = (tests: ComparisonTest[]) => {
  const onOpenDetails = jest.fn();
  const view = render(
    <ComparisonTests
      tests={tests}
      promptOf={r => (r as unknown as { prompt: string }).prompt}
      replyOf={r => r.test_output?.output ?? ''}
      onOpenDetails={onOpenDetails}
    />
  );
  return { ...view, onOpenDetails };
};
const row = (name: RegExp) => screen.queryByRole('button', { name });

describe('ComparisonTests', () => {
  beforeEach(() => jest.mocked(useMediaQuery).mockReturnValue(false));

  it('shows the first test that got worse, with both replies and why it failed', async () => {
    const { container } = show([
      test_('cost', 'regressed'),
      test_('stock', 'improved'),
      test_('hours', 'unchanged'),
    ]);
    const chosen = screen.getByRole('region', { name: 'Chosen test' });
    expect(chosen).toHaveTextContent('old cost');
    expect(chosen).toHaveTextContent('new cost');
    expect(chosen).toHaveTextContent('Price failed: No price given');
    expect(row(/^cost/)).toHaveTextContent('3 of 3 → 0 of 3');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('keeps tests without a change folded until asked', async () => {
    show([test_('cost', 'regressed'), test_('hours', 'unchanged')]);
    expect(row(/^hours/)).not.toBeInTheDocument();
    await userEvent.click(row(/1 test without a change/)!);
    expect(row(/^hours/)).toBeInTheDocument();
  });

  it('unfolds them when nothing changed', () => {
    show([test_('hours', 'unchanged')]);
    expect(row(/^hours/)).toBeInTheDocument();
  });

  it('shows the test that is picked', async () => {
    const { onOpenDetails } = show([
      test_('cost', 'regressed'),
      test_('stock', 'improved'),
    ]);
    await userEvent.click(row(/^stock/)!);
    expect(screen.getByRole('region')).toHaveTextContent('new stock');
    await userEvent.click(row(/Open details/)!);
    expect(onOpenDetails.mock.calls[0][0].id).toBe('stock');
  });

  it('finds a test in a folded group', async () => {
    show([test_('cost', 'regressed'), test_('hours', 'unchanged')]);
    await userEvent.type(screen.getByRole('textbox'), 'hours');
    expect(row(/^hours/)).toBeInTheDocument();
    expect(row(/^cost/)).not.toBeInTheDocument();
  });

  it('says so when a test was not in the baseline', () => {
    show([test_('new one')]);
    expect(row(/1 test not in the baseline/)).toBeInTheDocument();
    expect(screen.getByText('Not played')).toBeInTheDocument();
  });

  it('says Error, not 0 of 1, for a test that errored', () => {
    const errored = test_('cost', 'unclear');
    errored.current = result('cost', '', undefined, 'error');
    errored.currentRuns = { passed: 0, total: 0, other: 1 };
    show([errored]);
    expect(row(/1 test without a result to compare/)).toBeInTheDocument();
    expect(row(/^cost/)).toHaveTextContent('3 of 3 → Error');
    expect(screen.getByText('1 without pass or fail')).toBeInTheDocument();
  });

  it('folds a group during a search, and forgets it with the next one', async () => {
    show([test_('cost', 'regressed')]);
    const box = screen.getByRole('textbox');
    await userEvent.type(box, 'cos');
    await userEvent.click(row(/1 test now fails/)!);
    expect(row(/1 test now fails/)).toHaveAttribute('aria-expanded', 'false');
    await userEvent.type(box, 't');
    expect(row(/1 test now fails/)).toHaveAttribute('aria-expanded', 'true');
  });

  it('opens the details at once on a narrow screen', async () => {
    jest.mocked(useMediaQuery).mockReturnValue(true);
    const { onOpenDetails } = show([test_('cost', 'regressed')]);
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    await userEvent.click(row(/^cost/)!);
    expect(onOpenDetails).toHaveBeenCalledTimes(1);
  });

  it('says so when the runs played the tests a different number of times', () => {
    const one = test_('cost', 'regressed');
    const played = [result('cost', 'a'), result('cost', 'b')];
    show([{ ...one, currentResults: played, baselineResults: [played[0]] }]);
    expect(
      screen.getByText(/baseline played each test once, this run twice/)
    ).toBeInTheDocument();
  });

  it('says nothing of it when they played alike', () => {
    show([test_('cost', 'regressed')]);
    expect(screen.queryByText(/played each test/)).not.toBeInTheDocument();
  });
});
