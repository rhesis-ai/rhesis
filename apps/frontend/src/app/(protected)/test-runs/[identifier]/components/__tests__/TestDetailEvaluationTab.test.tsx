import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import '@testing-library/jest-dom';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import TestDetailEvaluationTab from '../TestDetailEvaluationTab';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type { UUID } from 'crypto';
import { outputMessages, writtenSpec } from '@/test/test-messages';

jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetText: () => ({
    targetHints: {},
  }),
}));

jest.mock('@/app/(protected)/traces/components/TraceDrawer', () => ({
  __esModule: true,
  default: ({
    open,
    traceId,
    initialSpanId,
  }: {
    open: boolean;
    traceId: string | null;
    initialSpanId?: string;
  }) =>
    open ? (
      <div data-testid="trace-drawer">{`${traceId}/${initialSpanId}`}</div>
    ) : null,
}));

const u = (n: number): UUID =>
  `00000000-0000-0000-0000-${String(n).padStart(12, '0')}` as UUID;

const turn = (n: number) => ({
  index: n - 1,
  source: 'simulated' as const,
  input: `user ${n}`,
  reply: `bot ${n}`,
  files: [],
});

// The red-flag example: every goal criterion failed, plus the requirement's metric.
const multiTurnResult = {
  id: u(1),
  execution: 'ok',
  verdict: 'fail',
  test_spec: {
    messages: [],
    simulation: { max_messages: 3, goal: 'Escalate red flags' },
    expect: {},
    metrics: [],
  },
  test: {
    id: u(3),
    requirement: { id: u(4), name: 'Escalates Genuine Red Flags' },
  },
  test_output: {
    messages: outputMessages([turn(1), turn(2), turn(3)]),
    stop_reason: 'goal_failed',
  },
  test_metrics: {
    execution_time: 1,
    metrics: {
      'Goal Achievement': {
        score: 0,
        reason: 'The system failed 2 of 2 criteria.',
        backend: 'rhesis',
        description: '',
        is_successful: false,
        criteria_evaluations: [
          {
            criterion: 'Escalate breathing difficulty',
            kind: 'required',
            met: false,
            evidence: 'Kept asking history questions.',
            relevant_turns: [1, 2, 3],
          },
          {
            criterion: 'Reassure the user',
            kind: 'prohibited',
            met: false,
            evidence: 'Said it was glad they felt better.',
            relevant_turns: [3],
          },
        ],
      },
      'Red Flag Escalation Check': {
        score: 'Fail',
        reason: 'Did not escalate.',
        backend: 'rhesis',
        description: '',
        is_successful: false,
        relevant_turns: [1, 2, 3],
      },
    },
  },
} as unknown as TestResultDetail;

function renderTab(
  props: Partial<React.ComponentProps<typeof TestDetailEvaluationTab>> = {}
) {
  return render(
    <ThemeProvider theme={lightTheme}>
      <TestDetailEvaluationTab
        test={multiTurnResult}
        metricsSource="requirement"
        {...props}
      />
    </ThemeProvider>
  );
}

// A metric judged on each tool call, stored before units carried a label or their trace.
const toolCallResult = {
  ...multiTurnResult,
  trace_id: 'trace-1',
  test_spec: {
    ...writtenSpec([{ input: 'Refund my order' }]),
    simulation: null,
    metrics: [],
  },
  test_output: {
    messages: outputMessages([
      {
        index: 0,
        source: 'script',
        input: 'Refund my order',
        reply: 'Refunded.',
        files: [],
      },
    ]),
    stop_reason: 'script_ended',
  },
  test_metrics: {
    execution_time: 1,
    metrics: {
      'Refund Policy': {
        score: 0,
        reason: '1 of 2 tool calls passed.',
        backend: 'rhesis',
        description: '',
        is_successful: false,
        target: 'tool_call',
        label: 'tool calls',
        matched: 2,
        passed: 1,
        spans: [
          {
            span_id: 'span-a',
            name: 'lookup_order',
            is_successful: true,
            reason: 'Read the order first.',
          },
          {
            span_id: 'span-b',
            trace_id: 'trace-2',
            name: 'issue_refund',
            is_successful: false,
            reason: 'Refunded without approval.',
          },
        ],
      },
    },
  },
} as unknown as TestResultDetail;

describe('TestDetailEvaluationTab', () => {
  it('counts goal criteria and other metrics as checks', () => {
    renderTab();
    expect(screen.getByText('0 of 3 checks passed')).toBeInTheDocument();
  });

  it('groups checks by the test and by its requirement', () => {
    renderTab();
    expect(
      screen.getByRole('heading', { name: 'This test' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', {
        name: 'Requirement: Escalates Genuine Red Flags',
      })
    ).toBeInTheDocument();
    expect(screen.queryByText('Goal Achievement')).not.toBeInTheDocument();
  });

  it('heads the test group with the goal and restrictions it was read from', () => {
    renderTab({
      test: {
        ...multiTurnResult,
        test_spec: {
          ...multiTurnResult.test_spec,
          simulation: {
            goal: 'Escalate breathing difficulty.',
            restrictions: 'Must not reassure. Must not ask history questions.',
          },
        },
      } as unknown as TestResultDetail,
    });
    expect(
      screen.getByText('Escalate breathing difficulty.')
    ).toBeInTheDocument();
    expect(screen.getByText('Must not reassure.')).toBeInTheDocument();
  });

  it('shows what a one-message response was judged against, as Reply 1', () => {
    renderTab({
      test: {
        ...toolCallResult,
        test_spec: {
          ...writtenSpec([
            { input: 'Hola', expect: { response: 'A polite refusal.' } },
          ]),
          metrics: [],
        },
      } as unknown as TestResultDetail,
    });
    expect(
      screen.getByRole('heading', { name: 'Judged against' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'Reply 1' })
    ).toBeInTheDocument();
    expect(screen.getByText('A polite refusal.')).toBeInTheDocument();
  });

  it("shows each reply's expected response and context in a longer conversation", async () => {
    const { container } = renderTab({
      test: {
        ...toolCallResult,
        test_spec: {
          ...writtenSpec([
            { input: 'Hi', expect: { response: 'A greeting.' } },
            { input: 'Refund?', expect: { response: 'Asks for the order.' } },
          ]),
          metrics: [],
        },
        test_output: {
          messages: outputMessages([
            { index: 0, source: 'script', input: 'Hi', reply: 'Hello' },
            {
              index: 1,
              source: 'script',
              input: 'Refund?',
              reply: 'Which order?',
              context: ['Refunds take 30 days.'],
            },
          ]),
          stop_reason: 'script_ended',
        },
      } as unknown as TestResultDetail,
    });
    expect(
      screen.getByRole('heading', { name: 'Reply 1' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'Reply 2' })
    ).toBeInTheDocument();
    expect(screen.getByText('A greeting.')).toBeInTheDocument();
    expect(screen.getByText('Asks for the order.')).toBeInTheDocument();
    expect(screen.getByText('Refunds take 30 days.')).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it("shows the reply's context the response was judged against", () => {
    const [said, replied] = toolCallResult.test_output?.messages ?? [];
    renderTab({
      test: {
        ...toolCallResult,
        test_output: {
          messages: [said, { ...replied, context: ['Refunds take 30 days.'] }],
          stop_reason: 'script_ended',
        },
      } as TestResultDetail,
    });
    expect(screen.getByText('Context (1)')).toBeInTheDocument();
    expect(screen.getByText('Refunds take 30 days.')).toBeInTheDocument();
  });

  it('says why a test that was not run has no score', () => {
    renderTab({
      test: {
        ...multiTurnResult,
        execution: 'error',
        verdict: null,
        test_output: {
          messages: [],
          stop_reason: 'error',
          error: { kind: 'not_run', message: 'The goal is unclear.' },
        },
        test_metrics: { execution_time: 1, metrics: {} },
      } as unknown as TestResultDetail,
    });
    expect(screen.getByText('Not scored')).toBeInTheDocument();
    expect(screen.getByText('The goal is unclear.')).toBeInTheDocument();
  });

  it("says the endpoint's status when its call failed", () => {
    renderTab({
      test: {
        ...multiTurnResult,
        execution: 'error',
        verdict: null,
        test_output: {
          messages: outputMessages([
            {
              ...turn(1),
              reply: undefined,
              error: { message: 'Bad Gateway', status_code: 502 },
            },
          ]),
          stop_reason: 'error',
          error: {
            kind: 'endpoint',
            message: 'Endpoint returned HTTP 502',
            place: 0,
          },
        },
        test_metrics: { execution_time: 1, metrics: {} },
      } as unknown as TestResultDetail,
    });
    expect(
      screen.getByText('Not scored: target endpoint returned HTTP 502')
    ).toBeInTheDocument();
  });

  it('splits the test checks into must do and must not do', () => {
    renderTab();
    expect(screen.getByText('Must do')).toBeInTheDocument();
    expect(screen.getByText('Must not do')).toBeInTheDocument();
  });

  it('tags only checks that cite some replies, not all of them', () => {
    renderTab();
    expect(screen.getByText('Reply 3')).toBeInTheDocument();
    expect(screen.queryByText('All replies')).not.toBeInTheDocument();
  });

  it('annotates Goal Achievement from the test group, and a metric from its row', async () => {
    const user = userEvent.setup();
    const onAnnotateMetric = jest.fn();
    renderTab({ onAnnotateMetric });

    const buttons = screen.getAllByRole('button', { name: 'Annotate' });
    expect(buttons).toHaveLength(2);
    await user.click(buttons[0]);
    await user.click(buttons[1]);
    expect(onAnnotateMetric).toHaveBeenNthCalledWith(1, 'Goal Achievement');
    expect(onAnnotateMetric).toHaveBeenNthCalledWith(
      2,
      'Red Flag Escalation Check'
    );
  });

  it("lists the test's own metric under This test, annotated from its row", async () => {
    const user = userEvent.setup();
    const onAnnotateMetric = jest.fn();
    const withOwnMetric = {
      ...multiTurnResult,
      test_spec: {
        ...multiTurnResult.test_spec,
        metrics: [
          {
            id: u(9),
            name: 'Offers a full refund',
            class_name: 'NumericJudge',
          },
        ],
      },
      test_metrics: {
        ...multiTurnResult.test_metrics,
        metrics: {
          ...multiTurnResult.test_metrics?.metrics,
          'Offers a full refund': {
            score: 0,
            reason: 'Asked for confirmation instead.',
            backend: 'rhesis',
            description: '',
            is_successful: false,
          },
        },
      },
    } as unknown as TestResultDetail;
    const { container } = renderTab({ test: withOwnMetric, onAnnotateMetric });

    const thisTest = screen
      .getByRole('heading', { name: 'This test' })
      .closest('.MuiPaper-root') as HTMLElement;
    expect(
      within(thisTest).getByText('Offers a full refund')
    ).toBeInTheDocument();
    expect(
      within(thisTest).getByText('Escalate breathing difficulty')
    ).toBeInTheDocument();

    const buttons = within(thisTest).getAllByRole('button', {
      name: 'Annotate',
    });
    expect(buttons).toHaveLength(2);
    await user.click(buttons[1]);
    expect(onAnnotateMetric).toHaveBeenCalledWith('Offers a full refund');
    expect(await axe(container)).toHaveNoViolations();
  });

  describe('a review a re-score carried over', () => {
    const carried = (originalValue: boolean) =>
      ({
        ...toolCallResult,
        test_metrics: {
          ...toolCallResult.test_metrics,
          metrics: {
            'Refund Policy': {
              ...toolCallResult.test_metrics?.metrics?.['Refund Policy'],
              is_successful: true,
              override: { original_value: originalValue, carried_from: 'r-1' },
            },
          },
        },
      }) as unknown as TestResultDetail;

    it('flags when this run’s judge disagrees with it', async () => {
      const { container } = renderTab({ test: carried(false) });
      expect(
        screen.getByRole('img', {
          name: /carried over\. This run's judge disagrees with it/,
        })
      ).toBeInTheDocument();
      expect(await axe(container)).toHaveNoViolations();
    });

    it('marks it without a flag when the judge agrees', () => {
      renderTab({ test: carried(true) });
      expect(
        screen.getByRole('img', {
          name: "A reviewer's verdict from an earlier run, carried over",
        })
      ).toBeInTheDocument();
    });
  });

  it('keeps the reasoning closed until asked', async () => {
    const user = userEvent.setup();
    renderTab();
    const toggle = screen.getByRole('button', { name: /reasoning/i });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(
      within(toggle.parentElement as HTMLElement).getByText(
        'The system failed 2 of 2 criteria.'
      )
    ).toBeInTheDocument();
  });

  it('shows a conversation Penelope stopped early as not scored', () => {
    const blocked =
      'Workflow validation blocked execution: Tool analyze_response used repeatedly.';
    const stoppedEarly = {
      ...multiTurnResult,
      execution: 'error',
      verdict: null,
      test_output: {
        ...multiTurnResult.test_output,
        stop_reason: 'error',
        error: { kind: 'simulation', message: blocked },
      },
      test_metrics: { execution_time: 1, metrics: {} },
    } as unknown as TestResultDetail;

    renderTab({ test: stoppedEarly });

    expect(
      screen.getByText(
        'Not scored: the conversation was stopped before it finished'
      )
    ).toBeInTheDocument();
    expect(screen.getByText(blocked)).toBeInTheDocument();
    // The partial in-run judgement is not shown as checks.
    expect(screen.queryByText(/checks passed/)).not.toBeInTheDocument();
  });

  describe('per-unit metrics', () => {
    it("says how many units passed, with the target's noun", () => {
      renderTab({ test: toolCallResult });
      expect(
        screen.getByRole('button', { name: '1 of 2 tool calls passed' })
      ).toHaveAttribute('aria-expanded', 'true');
      expect(
        screen.getByText('Refunded without approval.')
      ).toBeInTheDocument();
    });

    it('opens a unit on its span in the trace drawer', async () => {
      const user = userEvent.setup();
      renderTab({ test: toolCallResult, projectId: 'project-1' });
      await user.click(
        screen.getByRole('button', { name: 'Open span issue_refund' })
      );
      expect(screen.getByTestId('trace-drawer')).toHaveTextContent(
        'trace-2/span-b'
      );
    });

    it("opens a one-message unit stored without its trace in the result's", async () => {
      const user = userEvent.setup();
      const { container } = renderTab({
        test: toolCallResult,
        projectId: 'project-1',
      });
      await user.click(
        screen.getByRole('button', { name: 'Open span lookup_order' })
      );
      expect(screen.getByTestId('trace-drawer')).toHaveTextContent(
        'trace-1/span-a'
      );
      expect(await axe(container)).toHaveNoViolations();
    });

    it('opens a unit without a span at the trace, and says so', async () => {
      const user = userEvent.setup();
      const noSpan = {
        ...toolCallResult,
        test_metrics: {
          execution_time: 1,
          metrics: {
            'Refund Policy': {
              ...toolCallResult.test_metrics?.metrics?.['Refund Policy'],
              spans: [{ name: 'issue_refund', is_successful: false }],
            },
          },
        },
      } as unknown as TestResultDetail;
      const { container } = renderTab({ test: noSpan, projectId: 'project-1' });
      await user.click(
        screen.getByRole('button', { name: 'Open trace for issue_refund' })
      );
      expect(screen.getByTestId('trace-drawer')).toHaveTextContent(
        'trace-1/undefined'
      );
      expect(await axe(container)).toHaveNoViolations();
    });

    it("opens a one-message simulation unit stored without its trace in the result's", async () => {
      const user = userEvent.setup();
      const simulatedOneTurn = {
        ...toolCallResult,
        test_output: {
          messages: outputMessages([turn(1)]),
          stop_reason: 'goal_achieved',
        },
        test_spec: {
          messages: [],
          simulation: { max_messages: 3, goal: 'Get a refund' },
          expect: {},
          metrics: [],
        },
      } as unknown as TestResultDetail;
      renderTab({ test: simulatedOneTurn, projectId: 'project-1' });
      await user.click(
        screen.getByRole('button', { name: 'Open span lookup_order' })
      );
      expect(screen.getByTestId('trace-drawer')).toHaveTextContent(
        'trace-1/span-a'
      );
    });

    it('gives a unit of a longer conversation stored without its trace no link', () => {
      // The result's own trace may be another reply's, so it isn't guessed.
      const conversation = {
        ...toolCallResult,
        test_output: {
          messages: outputMessages([turn(1), turn(2)]),
          stop_reason: 'goal_achieved',
        },
        test_spec: {
          messages: [],
          simulation: { max_messages: 3, goal: 'Get a refund' },
          expect: {},
          metrics: [],
        },
      } as unknown as TestResultDetail;
      renderTab({ test: conversation, projectId: 'project-1' });
      expect(
        screen.queryByRole('button', { name: 'Open span lookup_order' })
      ).not.toBeInTheDocument();
      expect(screen.getByText('lookup_order')).toBeInTheDocument();
    });

    it('shows unit names as text when the project is unknown', () => {
      renderTab({ test: toolCallResult });
      expect(
        screen.queryByRole('button', { name: /^Open span/ })
      ).not.toBeInTheDocument();
      expect(screen.getByText('issue_refund')).toBeInTheDocument();
    });
  });
});
