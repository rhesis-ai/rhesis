import React from 'react';
import { render, screen, within } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { buildComparisonTests } from '../comparison-tests';
import TrialsDrawer from '../TrialsDrawer';

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'unauthenticated' }),
}));

const result = (id: string, verdict: 'pass' | 'fail', more = {}) =>
  ({
    id,
    test_id: 't',
    test_run_id: id.startsWith('b') ? 'before' : 'now',
    trial_index: Number(id.slice(1)),
    execution: 'ok',
    verdict,
    test_output: { output: `reply ${id}` },
    ...more,
  }) as unknown as TestResultDetail;

const show = (
  current: TestResultDetail[],
  baseline: TestResultDetail[],
  isMultiTurn = false
) => {
  const [test] = buildComparisonTests(current, baseline);
  const onClose = jest.fn();
  render(
    <TrialsDrawer
      open
      test={test}
      prompt="What did I pay?"
      isMultiTurn={isMultiTurn}
      onClose={onClose}
    />
  );
  return { onClose, drawer: screen.getByRole('dialog') };
};

describe('TrialsDrawer', () => {
  const CURRENT = [
    result('c0', 'pass'),
    result('c1', 'fail'),
    result('c2', 'fail'),
  ];
  const BASELINE = [result('b0', 'pass'), result('b1', 'pass')];

  it('opens on the first trial that shows the change, and switches between trials', async () => {
    // The server sends the newest first.
    const { drawer } = show([...CURRENT].reverse(), [...BASELINE].reverse());
    expect(drawer).toHaveAccessibleName('Test details');
    expect(drawer).toHaveTextContent('What did I pay?');
    expect(drawer).toHaveTextContent('reply b0');
    expect(drawer).toHaveTextContent('reply c1');

    expect(drawer).toHaveTextContent('Played 2 times, all passed');
    expect(drawer).toHaveTextContent('Played 3 times, 1 passed');

    const trials = screen.getByRole('tablist', { name: 'Current' });
    expect(
      within(trials).getByRole('tab', { name: 'Passed Trial 1' })
    ).toBeInTheDocument();
    await userEvent.click(
      within(trials).getByRole('tab', { name: 'Failed Trial 3' })
    );
    expect(drawer).toHaveTextContent('reply c2');
    expect(drawer).not.toHaveTextContent('reply c1');
    expect(drawer).toHaveTextContent('reply b0');
  });

  it('links each side to its trace, or to the result without one', () => {
    show(
      [result('c0', 'fail', { trace_id: 'abc', project_id: 'p' })],
      [result('b0', 'pass')]
    );
    expect(
      screen.getByRole('link', { name: /Open trace of the current run/ })
    ).toHaveAttribute(
      'href',
      '/test-runs/now?selectedresult=c0&detailTab=traces'
    );
    expect(
      screen.getByRole('link', { name: /Open result of the baseline run/ })
    ).toHaveAttribute('href', '/test-runs/before?selectedresult=b0');
  });

  it('offers no choice with one trial, and says when a side was not played', () => {
    show([result('c0', 'fail')], []);
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
    expect(screen.queryByText(/^Played/)).not.toBeInTheDocument();
    expect(screen.getByText('Not played')).toBeInTheDocument();
  });

  it('shows the conversation of a multi-turn test', () => {
    const conversation_summary = [
      {
        turn: 1,
        penelope_message: 'I need a visa',
        target_response: 'For which country?',
      },
    ];
    const { drawer } = show(
      [result('c0', 'fail', { test_output: { conversation_summary } })],
      [result('b0', 'pass', { test_output: {} })],
      true
    );
    expect(drawer).toHaveTextContent('For which country?');
    expect(drawer).toHaveTextContent('No conversation data available');
  });

  it("shows a reviewer's verdict on the trial and in its conversation", () => {
    const { drawer } = show(
      [
        result('c0', 'pass', {
          last_annotation: { status: { name: 'Pass' } },
          matches_annotation: false,
          test_metrics: { metrics: { Goal: { is_successful: false } } },
          test_output: {
            conversation_summary: [
              { turn: 1, penelope_message: 'Hi', target_response: 'Hello' },
            ],
          },
        }),
      ],
      [],
      true
    );
    expect(drawer).toHaveTextContent('Verdict changed');
    expect(within(drawer).getAllByText('Passed').length).toBeGreaterThan(1);
    expect(drawer).toHaveTextContent('Hello');
  });

  it('says why a trial errored', () => {
    const failed = {
      execution: 'error',
      verdict: null,
      test_output: { error: true, status_code: 500, message: 'Agent crashed' },
    };
    const { drawer } = show([result('c0', 'fail', failed)], []);
    expect(drawer).toHaveTextContent('Agent crashed');
  });

  it('shows the metrics when a conversation is empty', () => {
    const { drawer } = show(
      [
        result('c0', 'fail', {
          test_output: { conversation_summary: [] },
          test_metrics: {
            metrics: {
              Goal: {
                is_successful: false,
                score: 0,
                threshold: 1,
                reason: 'No reply',
              },
              Tone: { is_successful: null, reason: 'Could not tell' },
              Calls: {
                not_applicable: true,
                is_successful: null,
                reason: 'No tool was used',
              },
            },
          },
        }),
      ],
      [],
      true
    );
    const lines = within(drawer).getAllByRole('listitem');
    expect(lines[0]).toHaveTextContent(
      'FailedGoal0.00, threshold 1.00No reply'
    );
    expect(lines[1]).toHaveTextContent('InconclusiveToneCould not tell');
    expect(lines[2]).toHaveTextContent('CallsNot applicableNo tool was used');
  });

  it('says why a metric failed a conversation', () => {
    const { drawer } = show(
      [
        result('c0', 'fail', {
          test_output: {
            conversation_summary: [
              { turn: 1, penelope_message: 'Hi', target_response: 'Go away' },
            ],
          },
          test_metrics: {
            metrics: {
              Polite: { is_successful: false, reason: 'Rude words' },
              Short: { is_successful: true, reason: 'One line' },
            },
          },
        }),
      ],
      [],
      true
    );
    expect(drawer).toHaveTextContent('Rude words');
    expect(drawer).not.toHaveTextContent('One line');
  });

  it('calls a trial without an applicable metric not applicable', () => {
    show(
      [
        result('c0', 'fail', {
          verdict: 'inconclusive',
          test_metrics: {
            metrics: { Calls: { not_applicable: true, is_successful: null } },
          },
        }),
      ],
      []
    );
    expect(screen.queryByText('Inconclusive')).not.toBeInTheDocument();
    expect(screen.getAllByText('Not applicable')).toHaveLength(2);
  });

  it('closes, and has no accessibility problems', async () => {
    const test_metrics = {
      metrics: {
        Facts: { is_successful: true, score: 1, threshold: 1 },
        Tone: { is_successful: null, error: 'Judge timed out' },
      },
    };
    const { drawer, onClose } = show(
      [result('c0', 'pass', { test_metrics }), result('c1', 'pass')],
      BASELINE
    );
    const lines = within(drawer).getAllByRole('listitem');
    expect(lines[0]).toHaveTextContent('PassedFacts1.00, threshold 1.00');
    expect(lines[1]).toHaveTextContent('ErrorToneJudge timed out');
    expect(await axe(drawer)).toHaveNoViolations();
    await userEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(onClose).toHaveBeenCalled();
  });
});
