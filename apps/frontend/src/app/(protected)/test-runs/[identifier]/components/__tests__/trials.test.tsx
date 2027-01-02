import React from 'react';
import { render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { ExpectedToolCall } from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  countOf,
  groupTrials,
  isMixed,
  shownTrial,
  trialNumber,
} from '../trials';
import {
  metricCounts,
  metricFacts,
  metricPassed,
  toolFacts,
  type Fact,
} from '../trials-facts';
import TrialsHeader from '../TrialsHeader';

let mockToolCalls: ExpectedToolCall[][] | null = null;
jest.mock('@/hooks/useExpectedToolCalls', () => ({
  useTrialsToolCalls: () => mockToolCalls,
}));

type Verdict = 'pass' | 'fail' | 'error' | 'inconclusive';

function result(
  testId: string,
  trial: number,
  verdict: Verdict,
  extra: Partial<TestResultDetail> = {}
): TestResultDetail {
  return {
    id: `${testId}-${trial}`,
    test_id: testId,
    trial_index: trial,
    created_at: `2027-01-01T00:00:0${trial}`,
    execution: verdict === 'error' ? 'error' : 'ok',
    verdict: verdict === 'error' ? null : verdict,
    test_metrics: {
      metrics:
        verdict === 'pass' || verdict === 'fail'
          ? { Price: { is_successful: verdict === 'pass' } }
          : {},
    },
    ...extra,
  } as unknown as TestResultDetail;
}

const trials = (...verdicts: Verdict[]) =>
  verdicts.map((verdict, index) => result('a', index, verdict));

const text = (facts: Fact[]) =>
  facts
    .map(fact =>
      fact
        .map(piece => (typeof piece === 'string' ? piece : piece.name))
        .join('')
    )
    .join(' ');

describe('groupTrials', () => {
  it('leaves a run without trials as it was', () => {
    const results = [result('b', 0, 'pass'), result('a', 0, 'fail')];
    expect(groupTrials(results)).toEqual(results.map(one => [one]));
  });

  it('puts the trials of a test together, in order', () => {
    const [first, second] = trials('pass', 'fail');
    const other = result('b', 0, 'pass');
    expect(groupTrials([second, other, first])).toEqual([
      [first, second],
      [other],
    ]);
  });

  it('keeps two results of the same trial apart, as before', () => {
    const one = result('a', 0, 'fail');
    const again = result('a', 0, 'pass', { id: 'again' as never });
    expect(groupTrials([one, again])).toEqual([[one], [again]]);
  });

  it('counts the newest result of a trial that was written twice', () => {
    const old = result('a', 1, 'fail', { id: 'old' as never });
    const newest = result('a', 1, 'pass', { created_at: '2027-01-02' });
    const first = result('a', 0, 'pass');
    expect(groupTrials([old, newest, first])).toEqual([[first, newest]]);
  });

  it('does not group results without a test', () => {
    const lost = (trial: number) =>
      result('a', trial, 'pass', { test_id: undefined });
    expect(groupTrials([lost(0), lost(1)])).toHaveLength(2);
  });
});

describe('how the trials settle a test', () => {
  it.each<[Verdict[], number]>([
    [['pass', 'fail', 'fail'], 1],
    [['error', 'pass'], 1],
    [['inconclusive', 'error'], 1],
    [['pass', 'pass'], 0],
  ])('shows, of %j, trial index %i', (verdicts, index) => {
    const all = trials(...verdicts);
    expect(shownTrial(all)).toBe(all[index]);
    expect(trialNumber(all, all[index])).toBe(index + 1);
  });

  it('calls only passes beside fails mixed', () => {
    expect(isMixed(trials('pass', 'fail'))).toBe(true);
    expect(isMixed(trials('pass', 'error'))).toBe(false);
    expect(isMixed(trials('fail'))).toBe(false);
  });

  it('adds up comments over the trials', () => {
    const counts = { comments: 2, tasks: 0 };
    const all = [0, 1].map(n => result('a', n, 'pass', { counts } as never));
    expect(countOf(all, 'comments')).toBe(4);
    expect(countOf(all, 'tasks')).toBe(0);
  });
});

describe('metricFacts', () => {
  it('names the metric that failed only in this trial', () => {
    const all = trials('pass', 'fail', 'pass');
    expect(text(metricFacts(all, all[1]))).toBe(
      'Only in this trial: Price failed.'
    );
    expect(text(metricFacts(all, all[0]))).toBe(
      'Price passed in 2 of 3 trials.'
    );
  });

  it('says nothing when every trial agrees', () => {
    const all = trials('fail', 'fail');
    expect(metricFacts(all, all[0])).toEqual([]);
  });

  it('counts only the trials a metric judged', () => {
    expect(metricCounts(trials('pass', 'error', 'fail'), 'Price')).toEqual({
      passed: 1,
      judged: 2,
    });
  });
});

describe('toolFacts', () => {
  const calls = (...names: string[]) => names.map(name => ({ name }));

  it.each([
    [[calls('a'), calls('a')], 0, 'Every trial called a once.'],
    [[calls('a'), calls(), calls()], 0, 'Only this trial called a.'],
    [[calls('a'), calls(), calls('a')], 1, 'Only this trial did not call a.'],
    [
      [calls('a'), calls(), calls(), calls('a')],
      0,
      'a was called in 2 of 4 trials.',
    ],
    [
      [calls('a', 'a'), calls('a'), calls('a')],
      0,
      'a was called twice in this trial, and 1 to 2 times across the trials.',
    ],
    [[calls(), calls()], 0, ''],
  ])('%#', (all, shown, expected) => {
    expect(text(toolFacts(all, shown))).toBe(expected);
  });

  it('leaves out what is the same once something differs', () => {
    expect(text(toolFacts([calls('a', 'b'), calls('a')], 0))).toBe(
      'Only this trial called b.'
    );
  });
});

describe('TrialsHeader', () => {
  const show = (all: TestResultDetail[], shown: number) => {
    const onShowTrial = jest.fn();
    const view = render(
      <TrialsHeader
        trials={all}
        shown={all[shown]}
        onShowTrial={onShowTrial}
        question="How many?"
        active
      />
    );
    return { ...view, onShowTrial };
  };

  beforeEach(() => {
    mockToolCalls = null;
  });

  it('says how the trials went and moves between them', async () => {
    const all = trials('pass', 'fail', 'pass');
    const { container, onShowTrial } = show(all, 1);
    expect(screen.getByText('Trial 2 of 3')).toBeInTheDocument();
    expect(screen.getByText('Passed in 2 of 3 trials')).toBeInTheDocument();
    expect(
      screen.getByText('One failed trial fails the test.')
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next trial' }));
    expect(onShowTrial).toHaveBeenLastCalledWith(all[2]);
    await userEvent.click(
      screen.getByRole('button', { name: 'Trial 1, Passed' })
    );
    expect(onShowTrial).toHaveBeenLastCalledWith(all[0]);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('stops at both ends', async () => {
    const { onShowTrial } = show(trials('pass', 'pass'), 0);
    const previous = screen.getByRole('button', { name: 'Previous trial' });
    expect(previous).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(previous);
    expect(onShowTrial).not.toHaveBeenCalled();
    // It keeps the focus of someone who steps back to the first trial.
    expect(previous).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Next trial' })).toHaveAttribute(
      'aria-disabled',
      'false'
    );
    expect(screen.queryByText(/One failed trial/)).not.toBeInTheDocument();
  });

  it('says when a person changed a trial', () => {
    const changed = result('a', 1, 'pass', {
      test_metrics: { metrics: { Price: { is_successful: false } } },
      last_annotation: { status: { name: 'Pass' } },
      matches_annotation: false,
    } as never);
    show([result('a', 0, 'pass'), changed], 1);
    expect(
      screen.getByText('A person changed trial 2 to passed.')
    ).toBeInTheDocument();
  });

  it('marks the annotated trial', () => {
    const annotated = result('a', 0, 'pass', {
      annotation_summary: {
        test_result: {
          target_type: 'test_result',
          status: { name: 'Pass' },
        },
      },
    } as never);
    show([annotated, result('a', 1, 'fail')], 1);
    expect(
      screen.getByRole('button', { name: 'Trial 1, Passed, annotated' })
    ).toBeInTheDocument();
  });
});

it('leaves out a trial whose judge errored, unless a person gave the verdict', () => {
  const errored = { is_successful: false, error: 'timeout' };
  const withPrice = (trial: number, metric: object) =>
    result('a', trial, 'pass', {
      test_metrics: { metrics: { Price: metric } },
    } as never);
  const good = withPrice(0, { is_successful: true });
  const changed = { ...errored, is_successful: true, override: {} };
  expect(metricPassed([good, withPrice(1, errored)], 'Price')).toBe(true);
  expect(metricPassed([withPrice(0, errored)], 'Price')).toBe(false); // as before
  expect(metricPassed(trials('pass', 'fail'), 'Price')).toBe(false);
  expect(metricPassed(trials('pass', 'fail'), 'Other')).toBeNull();
  expect(metricCounts([good, withPrice(1, errored)], 'Price')).toEqual({
    passed: 1,
    judged: 1,
  });
  expect(metricCounts([good, withPrice(1, changed)], 'Price')).toEqual({
    passed: 2,
    judged: 2,
  });
});
