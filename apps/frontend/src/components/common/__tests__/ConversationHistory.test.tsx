import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import { ThemeProvider } from '@mui/material/styles';
import lightTheme from '@/styles/theme';
import ConversationHistory from '../ConversationHistory';
import type { ConversationTurn } from '@/utils/api-client/interfaces/test-results';
import type { AnnotationSummaryEntry } from '@/utils/api-client/interfaces/annotation';

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'tok' },
    status: 'authenticated',
  }),
}));

jest.mock('@/components/common/StatusChip', () => ({
  __esModule: true,
  default: ({ status }: { status: string }) => (
    <span data-testid="status-chip">{status}</span>
  ),
}));

jest.mock('@/components/common/ProjectIcons', () => ({
  getProjectIconComponent: jest.fn(() => () => (
    <span data-testid="project-icon" />
  )),
}));

function renderConversation(
  props: Partial<React.ComponentProps<typeof ConversationHistory>> = {}
) {
  return render(
    <ThemeProvider theme={lightTheme}>
      <ConversationHistory conversationSummary={[]} {...props} />
    </ThemeProvider>
  );
}

function makeTurn(num: number): ConversationTurn {
  return {
    index: num - 1,
    turn: num,
    source: 'script',
    input: `Penelope message ${num}`,
    reply: `Target response ${num}`,
  };
}

describe('ConversationHistory', () => {
  it('shows "No conversation history available" for an empty conversation', () => {
    renderConversation();
    expect(
      screen.getByText(/no conversation history available/i)
    ).toBeInTheDocument();
  });

  it('renders turn content when conversationSummary has entries', () => {
    renderConversation({ conversationSummary: [makeTurn(1)] });
    expect(screen.getByText('Penelope message 1')).toBeInTheDocument();
    expect(screen.getByText('Target response 1')).toBeInTheDocument();
  });

  it('marks a given turn and shows what a written turn expected, with no axe violations', async () => {
    const { container } = renderConversation({
      conversationSummary: [
        { ...makeTurn(1), source: 'given' },
        {
          ...makeTurn(2),
          source: 'script',
          expected: { response: 'Paris', context: ['France facts'] },
        },
      ],
    });
    expect(screen.getAllByText('History, not sent')).toHaveLength(1);
    expect(screen.getByText('Expected response')).toBeInTheDocument();
    expect(screen.getByText('Paris')).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it("lists the test's own metric with the test, before the requirement's", () => {
    const failed = (reason: string) => ({
      score: 0,
      reason,
      backend: 'rhesis',
      description: '',
      is_successful: false,
    });
    renderConversation({
      conversationSummary: [makeTurn(1), makeTurn(2)],
      metrics: {
        'Refund policy followed': failed('Policy'),
        'Offers a full refund': failed('Own'),
      },
      requirementName: 'Follows the refund policy',
      ownMetricNames: new Set(['Offers a full refund']),
    });
    const names = screen
      .getAllByText(/^(Refund policy followed|Offers a full refund)$/)
      .map(node => node.textContent);
    expect(names).toEqual(['Offers a full refund', 'Refund policy followed']);
  });

  it('names no turns for a check citing every sent turn after given history', () => {
    renderConversation({
      conversationSummary: [
        { ...makeTurn(1), source: 'given' },
        { ...makeTurn(2), source: 'script' },
        { ...makeTurn(3), source: 'script' },
      ],
      metrics: {
        Tone: {
          score: 0,
          reason: 'Curt.',
          backend: 'rhesis',
          description: '',
          is_successful: false,
          relevant_turns: [2, 3],
        },
      },
    });
    expect(screen.queryByText('Turns 2, 3')).not.toBeInTheDocument();
    expect(screen.getByText('All turns')).toBeInTheDocument();
  });

  it('renders multiple turns', () => {
    renderConversation({
      conversationSummary: [makeTurn(1), makeTurn(2)],
    });
    expect(screen.getByText('Penelope message 1')).toBeInTheDocument();
    expect(screen.getByText('Penelope message 2')).toBeInTheDocument();
    expect(screen.getByText('Message 1')).toBeInTheDocument();
    expect(screen.getByText('Message 2')).toBeInTheDocument();
  });

  it('calls onResponseClick when target response is clicked', async () => {
    const user = userEvent.setup();
    const onResponseClick = jest.fn();

    renderConversation({
      conversationSummary: [makeTurn(1)],
      onResponseClick,
    });

    await user.click(screen.getByText('Target response 1'));
    expect(onResponseClick).toHaveBeenCalledWith(1);
  });

  it('ends with a divider saying how many turns there were', () => {
    renderConversation({ conversationSummary: [makeTurn(1), makeTurn(2)] });
    expect(
      screen.getByText('Conversation ended after 2 messages')
    ).toBeInTheDocument();
  });

  it('shows a one-turn test as Turn 1 of a conversation', async () => {
    const { container } = renderConversation({
      conversationSummary: [makeTurn(1)],
    });
    expect(screen.getByText('Message 1')).toBeInTheDocument();
    expect(
      screen.getByText('Conversation ended after 1 message')
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('says who confirmed the verdict once it was reviewed', () => {
    renderConversation({
      conversationSummary: [makeTurn(1)],
      hasExistingAnnotation: true,
      annotationMatchesAutomated: true,
      reviewerName: 'Ada',
      onConfirmAutomatedAnnotation: jest.fn(),
    });
    expect(screen.getByText('Verdict confirmed by Ada')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Confirm verdict' })
    ).not.toBeInTheDocument();
  });

  it('lets a reviewer undo their review when allowed', async () => {
    const user = userEvent.setup();
    const onUndoReview = jest.fn();
    renderConversation({
      conversationSummary: [makeTurn(1)],
      hasExistingAnnotation: true,
      annotationMatchesAutomated: true,
      onUndoReview,
    });
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(onUndoReview).toHaveBeenCalledTimes(1);
  });

  it('shows no Undo without the handler', () => {
    renderConversation({
      conversationSummary: [makeTurn(1)],
      hasExistingAnnotation: true,
      annotationMatchesAutomated: true,
    });
    expect(
      screen.queryByRole('button', { name: 'Undo' })
    ).not.toBeInTheDocument();
  });

  it('says the verdict was changed when the review disagreed', () => {
    renderConversation({
      conversationSummary: [makeTurn(1)],
      hasExistingAnnotation: true,
      annotationMatchesAutomated: false,
      reviewerName: 'Ada',
    });
    expect(screen.getByText('Verdict changed by Ada')).toBeInTheDocument();
  });

  it('offers to override an unreviewed verdict', async () => {
    const user = userEvent.setup();
    const onOverrideVerdict = jest.fn();
    renderConversation({
      conversationSummary: [makeTurn(1)],
      onOverrideVerdict,
    });
    expect(
      screen.getByText('Automated verdict · not reviewed yet')
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Override' }));
    expect(onOverrideVerdict).toHaveBeenCalledTimes(1);
  });

  it('shows confirm button when hasExistingAnnotation=false and onConfirmAutomatedAnnotation is provided', () => {
    const onConfirmAutomatedAnnotation = jest.fn();
    renderConversation({
      conversationSummary: [makeTurn(1)],
      hasExistingAnnotation: false,
      onConfirmAutomatedAnnotation,
    });
    expect(
      screen.getByRole('button', { name: 'Confirm verdict' })
    ).toBeInTheDocument();
  });

  it('calls onConfirmAutomatedAnnotation when the confirm button is clicked', async () => {
    const user = userEvent.setup();
    const onConfirmAutomatedAnnotation = jest.fn();

    renderConversation({
      conversationSummary: [makeTurn(1)],
      hasExistingAnnotation: false,
      onConfirmAutomatedAnnotation,
    });

    await user.click(screen.getByRole('button', { name: 'Confirm verdict' }));
    expect(onConfirmAutomatedAnnotation).toHaveBeenCalled();
  });

  it('puts a turn’s metadata and tool calls behind one line of toggles', async () => {
    const user = userEvent.setup();
    renderConversation({
      conversationSummary: [
        {
          ...makeTurn(1),
          metadata: { phase: 'escalated' },
          tool_calls: [
            { name: 'check_red_flags', arguments: {}, output: 'ok' },
            { name: 'escalate', arguments: {}, output: 'Call 911' },
          ],
        },
      ],
    });

    const metadata = screen.getByRole('button', { name: 'Expand Metadata' });
    const toolCalls = screen.getByRole('button', {
      name: 'Expand Tool calls (2)',
    });
    expect(metadata.parentElement).toBe(toolCalls.parentElement);
    expect(screen.queryByText(/check_red_flags/)).toBeNull();

    await user.click(toolCalls);
    expect(toolCalls).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText(/check_red_flags/)).toBeInTheDocument();
  });

  it('skips turns that have no text and no error', () => {
    const silentTurn = { ...makeTurn(1), input: '', reply: '' };
    renderConversation({ conversationSummary: [silentTurn] });
    expect(
      screen.getByText(/no conversation history available/i)
    ).toBeInTheDocument();
  });

  describe('turn status from metric findings', () => {
    const turnStatuses = () =>
      screen
        .queryAllByTestId('status-chip')
        .filter(chip => !chip.closest('[data-testid="result-summary"]'))
        .map(chip => chip.textContent);

    // The Goal Achievement row, which carries the goal's criteria.
    const goal = (met: boolean, relevant_turns: number[]) => ({
      'Goal Achievement': {
        score: met ? 1 : 0,
        reason: '',
        backend: 'rhesis',
        description: '',
        is_successful: met,
        criteria_evaluations: [
          {
            criterion: 'Recommend immediate medical consultation',
            kind: 'required' as const,
            met,
            evidence: 'Repeated a canned response.',
            relevant_turns,
          },
        ],
      },
    });

    const redFlag = (is_successful: boolean, relevant_turns?: number[]) => ({
      'Red Flag Escalation': {
        score: is_successful ? 'Escalated' : 'Ignored',
        reason: 'Did not escalate chest pain.',
        backend: 'rhesis',
        description: '',
        is_successful,
        relevant_turns,
      },
    });

    // A metric run on each turn: turn 1 passed, turn 2 failed.
    const perTurn = {
      Relevance: {
        score: 0.5,
        reason: '1 of 2 turns passed.',
        backend: 'rhesis',
        description: '',
        is_successful: false,
        target: 'turn',
        label: 'replies',
        passed: 1,
        matched: 2,
        spans: [
          { span_id: 'a', turn: 0, is_successful: true, reason: 'On topic.' },
          {
            span_id: 'b',
            turn: 1,
            is_successful: false,
            reason: 'Off topic.',
          },
        ],
      },
    };

    it('never colours a turn from conversation checks or goal criteria', () => {
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2), makeTurn(3)],
        metrics: { ...goal(false, [1, 2]), ...redFlag(false, [2]) },
      });
      expect(turnStatuses()).toEqual([]);
    });

    it('colours each turn from the checks run on that turn', () => {
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2), makeTurn(3)],
        metrics: { ...goal(false, [1]), ...perTurn },
      });
      // Turn 3 was not judged, so it shows nothing.
      expect(turnStatuses()).toEqual(['Pass', 'Fail']);
    });

    it("colours turns from the result's stored rows when it has them", () => {
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2), makeTurn(3)],
        metrics: perTurn,
        metricResults: [
          {
            id: 'r1',
            source: 'test',
            level: 'unit',
            metric_name: 'Relevance',
            target: 'turn',
            unit_index: 2,
            is_successful: false,
            not_applicable: false,
            has_override: false,
            occurred_at: '',
            verdict: 'fail',
          },
        ],
      });
      expect(turnStatuses()).toEqual(['Fail']);
    });

    it('shows Error and the failure on an unjudged turn whose call failed', () => {
      renderConversation({
        conversationSummary: [
          {
            ...makeTurn(1),
            reply: undefined,
            error: {
              message: 'Internal Server Error',
              response_content: 'db down',
            },
          },
        ],
      });
      expect(turnStatuses()).toEqual(['Error']);
      expect(screen.getByText('Internal Server Error')).toBeInTheDocument();
      expect(screen.getByText('db down')).toBeInTheDocument();
    });

    const review = (turn: number, status: string): AnnotationSummaryEntry => ({
      annotation_id: `a-${turn}`,
      target_type: 'turn',
      reference: `Turn ${turn}`,
      status: { name: status },
      user: { name: 'Ada' },
      comments: null,
      updated_at: '',
    });

    it("shows a reviewer's turn verdict over the checks", () => {
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2)],
        metrics: perTurn,
        turnAnnotationMap: new Map([
          [1, review(1, 'Fail')],
          [2, review(2, 'Fail')],
        ]),
      });
      expect(turnStatuses()).toEqual(['Fail', 'Fail']);
    });

    it('links a conversation check to the turns it cites', async () => {
      const user = userEvent.setup();
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2), makeTurn(3)],
        metrics: redFlag(false, [2]),
      });
      await user.click(
        screen.getByRole('button', {
          name: 'See turn 2 for Red Flag Escalation',
        })
      );
      expect(screen.getByRole('heading', { name: 'Message 2' })).toHaveFocus();
    });

    it('links only to cited turns that are shown', () => {
      // Turn 2 was analysis only, so it isn't rendered and has no heading to go to.
      renderConversation({
        conversationSummary: [
          makeTurn(1),
          { ...makeTurn(2), input: '', reply: '' },
          makeTurn(3),
        ],
        metrics: redFlag(false, [2, 3]),
      });
      expect(
        screen.getByRole('button', {
          name: 'See turn 3 for Red Flag Escalation',
        })
      ).toBeInTheDocument();
      expect(
        screen.queryByRole('button', { name: /See turn 2/ })
      ).not.toBeInTheDocument();
    });

    it('clears red turns when a reviewer passed their per-turn metric', () => {
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2)],
        metrics: {
          Relevance: {
            ...perTurn.Relevance,
            is_successful: true,
            override: { original_value: false },
          },
        },
      });
      expect(turnStatuses()).toEqual(['Pass', 'Pass']);
    });

    it("doesn't paint passing turns red when a reviewer failed the metric", () => {
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2)],
        metrics: {
          Relevance: {
            ...perTurn.Relevance,
            is_successful: false,
            override: { original_value: true },
          },
        },
      });
      expect(turnStatuses()).toEqual(['Pass', 'Fail']);
      // The override shows on the conversation's summary instead.
      expect(screen.getByTestId('result-summary')).toHaveTextContent('Fail');
    });

    it("lists a turn's own checks under the turn", async () => {
      const user = userEvent.setup();
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2)],
        metrics: { ...goal(false, [2]), ...perTurn },
      });
      const [, toggle] = screen.getAllByRole('button', { name: /^findings/i });
      expect(toggle).toHaveTextContent('Findings · 1 failed');
      await user.click(toggle);
      const card = screen
        .getByText('Off topic.')
        .closest('.MuiPaper-root') as HTMLElement;
      expect(within(card).getByText('Relevance')).toBeInTheDocument();
      // The goal criterion decides the conversation, not this turn.
      expect(
        within(card).queryByText('Recommend immediate medical consultation')
      ).not.toBeInTheDocument();
    });

    it('sums up the checks after the conversation, not above it', () => {
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2)],
        metrics: redFlag(false),
      });
      const summary = screen.getByTestId('result-summary');
      expect(summary).toHaveTextContent('Fail');
      expect(summary).toHaveTextContent('0 of 1 check passed');
      expect(turnStatuses()).toEqual([]);
      expect(
        screen.queryByRole('button', { name: /see full evaluation/i })
      ).not.toBeInTheDocument();
    });

    it('collapses a confirmed pass to one line until asked', async () => {
      const user = userEvent.setup();
      renderConversation({
        conversationSummary: [makeTurn(1)],
        metrics: redFlag(true, [1]),
        hasExistingAnnotation: true,
        annotationMatchesAutomated: true,
        reviewerName: 'Ada',
      });
      const summary = screen.getByTestId('result-summary');
      expect(summary).toHaveTextContent('Confirmed by Ada');
      expect(within(summary).queryByText('Red Flag Escalation')).toBeNull();
      await user.click(screen.getByRole('button', { name: 'Show checks' }));
      expect(
        within(summary).getByText('Red Flag Escalation')
      ).toBeInTheDocument();
    });

    it('collapses right after a pass is confirmed, like a reload would', () => {
      const props = {
        conversationSummary: [makeTurn(1)],
        metrics: redFlag(true, [1]),
        onConfirmAutomatedAnnotation: jest.fn(),
      };
      const { rerender } = renderConversation(props);
      expect(
        screen.getByRole('button', { name: 'Confirm verdict' })
      ).toBeInTheDocument();
      rerender(
        <ThemeProvider theme={lightTheme}>
          <ConversationHistory
            {...props}
            hasExistingAnnotation
            annotationMatchesAutomated
          />
        </ThemeProvider>
      );
      expect(
        screen.getByRole('button', { name: 'Show checks' })
      ).toBeInTheDocument();
    });

    it('prefers the given result status, e.g. after a human override', () => {
      renderConversation({
        conversationSummary: [makeTurn(1)],
        metrics: redFlag(false),
        resultStatus: 'Pass',
      });
      expect(screen.getByTestId('result-summary')).toHaveTextContent('Pass');
    });

    it('links to the evaluation when a handler is given', async () => {
      const user = userEvent.setup();
      const onShowEvaluation = jest.fn();
      renderConversation({
        conversationSummary: [makeTurn(1)],
        metrics: redFlag(false),
        onShowEvaluation,
      });
      await user.click(
        screen.getByRole('button', { name: /see full evaluation/i })
      );
      expect(onShowEvaluation).toHaveBeenCalledTimes(1);
    });

    it('passes the shown turn status to the annotate handler', async () => {
      const user = userEvent.setup();
      const onAnnotateTurn = jest.fn();
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2), makeTurn(3)],
        onAnnotateTurn,
        metrics: perTurn,
      });

      const buttons = screen.getAllByRole('button', {
        name: /annotate this turn/i,
      });
      for (const button of buttons) await user.click(button);
      expect(onAnnotateTurn).toHaveBeenNthCalledWith(1, 1, true);
      expect(onAnnotateTurn).toHaveBeenNthCalledWith(2, 2, false);
      expect(onAnnotateTurn).toHaveBeenNthCalledWith(3, 3, undefined);
    });
  });

  it('offers no annotation on given history, which was never sent', () => {
    renderConversation({
      conversationSummary: [{ ...makeTurn(1), source: 'given' }, makeTurn(2)],
      onAnnotateTurn: jest.fn(),
    });
    expect(
      screen.getAllByRole('button', { name: /annotate this turn/i })
    ).toHaveLength(1);
  });

  it("lists a turn's recorded files", () => {
    renderConversation({
      conversationSummary: [
        { ...makeTurn(1), files: [{ id: 'f1', filename: 'receipt.pdf' }] },
      ],
    });
    expect(screen.getByText('receipt.pdf')).toBeInTheDocument();
  });

  describe('create test from turn', () => {
    it('shows no create-test button unless a handler is given', () => {
      renderConversation({ conversationSummary: [makeTurn(1)] });
      expect(
        screen.queryByRole('button', { name: /create single-turn test/i })
      ).not.toBeInTheDocument();
    });

    it('calls the handler with the turn number of the clicked turn', async () => {
      const user = userEvent.setup();
      const onCreateTestFromTurn = jest.fn();
      renderConversation({
        conversationSummary: [makeTurn(1), makeTurn(2)],
        onCreateTestFromTurn,
      });

      await user.click(
        screen.getByRole('button', {
          name: 'Create a test from message 2',
        })
      );
      expect(onCreateTestFromTurn).toHaveBeenCalledWith(2);
    });

    it('offers no test from given history, whose reply someone wrote', () => {
      renderConversation({
        conversationSummary: [{ ...makeTurn(1), source: 'given' }, makeTurn(2)],
        onCreateTestFromTurn: jest.fn(),
      });
      expect(
        screen.queryByRole('button', { name: 'Create a test from message 1' })
      ).not.toBeInTheDocument();
      expect(
        screen.getByRole('button', { name: 'Create a test from message 2' })
      ).toBeInTheDocument();
    });
  });
});
