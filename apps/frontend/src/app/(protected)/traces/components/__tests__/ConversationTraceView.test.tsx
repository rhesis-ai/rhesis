import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import ConversationTraceView from '../ConversationTraceView';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { outputMessages } from '@/test/test-messages';
import type {
  SpanNode,
  TraceDetailResponse,
} from '@/utils/api-client/interfaces/telemetry';

const mockUseCan = jest.fn(() => true);

jest.mock('@/components/common/Can', () => ({
  useCan: () => mockUseCan(),
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({})),
}));

// Stand-in that exposes the per-turn hooks as plain buttons.
jest.mock('@/components/common/ConversationHistory', () => ({
  __esModule: true,
  default: ({
    conversationSummary,
    onCreateTestFromTurn,
    onResponseClick,
    turnChecks,
    metricResults,
  }: {
    conversationSummary: { turn: number; source?: string }[];
    onCreateTestFromTurn?: (turnNumber: number) => void;
    onResponseClick?: (turnNumber: number) => void;
    turnChecks?: Map<number, { label: string; passed: boolean | null }[]>;
    metricResults?: { id: string }[];
  }) => (
    <>
      <span data-testid="turn-checks">
        {turnChecks
          ? [...turnChecks.entries()]
              .map(
                ([turn, checks]) =>
                  `${turn}:${checks.map(c => `${c.label}=${c.passed}`).join(',')}`
              )
              .join(' ')
          : 'from result'}
      </span>
      <span data-testid="turns">
        {conversationSummary.map(t => `${t.turn}:${t.source}`).join(' ')}
      </span>
      <span data-testid="metric-results">
        {(metricResults ?? []).map(r => r.id).join(',')}
      </span>
      {onCreateTestFromTurn && (
        <button onClick={() => onCreateTestFromTurn(2)}>turn-2-test</button>
      )}
      {onResponseClick && (
        <button onClick={() => onResponseClick(2)}>turn-2-response</button>
      )}
    </>
  ),
}));

jest.mock('@/components/tests/CreateTestFromConversationDrawer', () => ({
  __esModule: true,
  default: ({
    messages,
    endpointId,
    initialKeepAs,
  }: {
    messages: Array<{ role: string; content: string }>;
    endpointId?: string;
    initialKeepAs?: string;
  }) => (
    <div data-testid="test-drawer">
      <span data-testid="endpoint">{endpointId}</span>
      <span data-testid="keep-as">{initialKeepAs}</span>
      <span data-testid="messages">
        {messages.map(m => `${m.role}:${m.content}`).join('|')}
      </span>
    </div>
  ),
}));

const span = (input: string, output: string): SpanNode =>
  ({
    span_id: input,
    start_time: '2026-10-05T10:00:00Z',
    status_code: 'OK',
    attributes: {
      'rhesis.conversation.input': input,
      'rhesis.conversation.output': output,
    },
  }) as unknown as SpanNode;

const rootSpans = [
  span('Berlin to Paris?', 'Try Air France.'),
  span('And to New York?', 'Corvane Airways.'),
];

const trace = {
  trace_id: 't-1',
  conversation_id: 'c-1',
  endpoint: { id: 'endpoint-1', name: 'travel_agent_chat' },
  root_spans: rootSpans,
} as unknown as TraceDetailResponse;

function renderView() {
  return render(<ConversationTraceView trace={trace} rootSpans={rootSpans} />);
}

describe('ConversationTraceView create test', () => {
  beforeEach(() => mockUseCan.mockReturnValue(true));

  it('opens a draft with the whole conversation', async () => {
    const user = userEvent.setup();
    renderView();

    await user.click(
      await screen.findByRole('button', {
        name: 'Save the conversation as a test',
      })
    );

    expect(screen.getByTestId('endpoint')).toHaveTextContent('endpoint-1');
    expect(screen.getByTestId('messages')).toHaveTextContent(
      'user:Berlin to Paris?|assistant:Try Air France.|user:And to New York?|assistant:Corvane Airways.'
    );
  });

  afterEach(() =>
    (ApiClientFactory as unknown as jest.Mock).mockImplementation(() => ({}))
  );

  it('opens a draft with the turns up to the clicked one', async () => {
    const user = userEvent.setup();
    renderView();

    await user.click(
      await screen.findByRole('button', { name: 'turn-2-test' })
    );

    expect(screen.getByTestId('messages')).toHaveTextContent(
      'user:Berlin to Paris?|assistant:Try Air France.|user:And to New York?|assistant:Corvane Airways.'
    );
    expect(screen.getByTestId('keep-as')).toHaveTextContent('written');
  });

  it("keeps a result's history as history in the draft", async () => {
    (ApiClientFactory as unknown as jest.Mock).mockImplementation(() => ({
      getTestResultsClient: () => ({
        getTestResult: async () => ({
          id: 'r-1',
          test_output: {
            messages: outputMessages([
              { index: 0, source: 'given', input: 'zero', reply: 'ok' },
              { index: 1, source: 'script', input: 'one', reply: 'fine' },
              { index: 2, source: 'script', input: 'two', reply: 'done' },
            ]),
            stop_reason: 'script_ended',
          },
        }),
      }),
    }));
    const user = userEvent.setup();
    render(
      <ConversationTraceView
        trace={{ ...trace, test_result: { id: 'r-1' } } as TraceDetailResponse}
        rootSpans={rootSpans}
      />
    );

    await user.click(
      await screen.findByRole('button', { name: 'turn-2-test' })
    );

    expect(screen.getByTestId('messages')).toHaveTextContent(
      'user:zero|assistant:ok|user:one|assistant:fine'
    );
    expect(screen.getByTestId('keep-as')).toHaveTextContent('given');
  });

  it('hides both buttons from users who cannot create tests', async () => {
    mockUseCan.mockReturnValue(false);
    renderView();

    await waitFor(() =>
      expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    );
    expect(
      screen.queryByRole('button', {
        name: 'Save the conversation as a test',
      })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'turn-2-test' })
    ).not.toBeInTheDocument();
  });
});

describe('ConversationTraceView turn click', () => {
  it('hands the turn to onTurnClick when given', async () => {
    const user = userEvent.setup();
    const onTurnClick = jest.fn();
    const onSpanSelect = jest.fn();
    render(
      <ConversationTraceView
        trace={trace}
        rootSpans={rootSpans}
        onSpanSelect={onSpanSelect}
        onTurnClick={onTurnClick}
      />
    );

    await user.click(
      await screen.findByRole('button', { name: 'turn-2-response' })
    );

    expect(onTurnClick).toHaveBeenCalledWith(2);
    expect(onSpanSelect).not.toHaveBeenCalled();
  });

  it('selects the turn’s root span without onTurnClick', async () => {
    const user = userEvent.setup();
    const onSpanSelect = jest.fn();
    render(
      <ConversationTraceView
        trace={trace}
        rootSpans={rootSpans}
        onSpanSelect={onSpanSelect}
      />
    );

    await user.click(
      await screen.findByRole('button', { name: 'turn-2-response' })
    );

    expect(onSpanSelect).toHaveBeenCalledWith(rootSpans[1]);
  });
});

describe('ConversationTraceView turn colours', () => {
  const judged = (input: string, tone: boolean): SpanNode =>
    ({
      ...span(input, 'ok'),
      trace_metrics: {
        turn_metrics: { metrics: { Tone: { is_successful: tone } } },
        conversation_metrics: {
          metrics: { 'Red Flag': { is_successful: false } },
        },
      },
    }) as unknown as SpanNode;

  afterEach(() =>
    (ApiClientFactory as unknown as jest.Mock).mockImplementation(() => ({}))
  );

  it("colours a production turn from its own root span's metrics", async () => {
    const spans = [judged('one', true), judged('two', false)];
    render(
      <ConversationTraceView
        trace={{ ...trace, root_spans: spans } as TraceDetailResponse}
        rootSpans={spans}
      />
    );
    // The failed conversation metric colours no turn.
    expect(await screen.findByTestId('turn-checks')).toHaveTextContent(
      '1:Tone=true 2:Tone=false'
    );
  });

  it("colours a test's turns from the test result, not the spans", async () => {
    (ApiClientFactory as unknown as jest.Mock).mockImplementation(() => ({
      getTestResultsClient: () => ({
        getTestResult: async () => ({
          id: 'r-1',
          test_output: {
            messages: outputMessages([
              { index: 0, source: 'given', input: 'zero', reply: 'ok' },
              { index: 1, source: 'script', input: 'one', reply: 'ok' },
            ]),
            stop_reason: 'script_ended',
          },
          metric_results: [{ id: 'row-1' }],
        }),
      }),
    }));
    const spans = [judged('one', false)];
    render(
      <ConversationTraceView
        trace={
          {
            ...trace,
            root_spans: spans,
            test_result: { id: 'r-1' },
          } as TraceDetailResponse
        }
        rootSpans={spans}
      />
    );
    expect(await screen.findByTestId('turn-checks')).toHaveTextContent(
      'from result'
    );
    expect(screen.getByTestId('metric-results')).toHaveTextContent('row-1');
    // Given turns keep their source, so the conversation marks them.
    expect(screen.getByTestId('turns')).toHaveTextContent('1:given 2:script');
  });
});
