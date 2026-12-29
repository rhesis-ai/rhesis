import React from 'react';
import { act, render, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import TestDetailConversationTab from '../TestDetailConversationTab';
import type {
  ConversationTurn,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import type { UUID } from 'crypto';
import { outputMessages, writtenSpec } from '@/test/test-messages';

// ---- Stub children: capture what ConversationHistory and TraceDrawer get ----

let lastSummary: ConversationTurn[] = [];
let lastOnResponseClick: ((turnNumber: number) => void) | undefined;
let lastOnAnnotateTurn: ((turnNumber: number) => void) | undefined;
let lastDrawerProps: {
  open?: boolean;
  traceId?: string | null;
  projectId?: string;
  initialTurnIndex?: number;
} = {};

jest.mock('@/components/common/ConversationHistory', () => ({
  __esModule: true,
  default: ({
    conversationSummary,
    onResponseClick,
    onAnnotateTurn,
  }: {
    conversationSummary: ConversationTurn[];
    onResponseClick?: (turnNumber: number) => void;
    onAnnotateTurn?: (turnNumber: number) => void;
  }) => {
    lastSummary = conversationSummary;
    lastOnResponseClick = onResponseClick;
    lastOnAnnotateTurn = onAnnotateTurn;
    return null;
  },
}));

jest.mock('@/app/(protected)/traces/components/TraceDrawer', () => ({
  __esModule: true,
  default: (props: typeof lastDrawerProps) => {
    lastDrawerProps = props;
    return null;
  },
}));

let mockSessionStatus = 'unauthenticated';

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: mockSessionStatus }),
}));

const mockListTraces = jest.fn();
const mockGetTrace = jest.fn();
const mockGetSpanFiles = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTelemetryClient: () => ({
      listTraces: mockListTraces,
      getTrace: mockGetTrace,
    }),
    getFilesClient: () => ({ getSpanFiles: mockGetSpanFiles }),
  })),
}));

// ---- Fixtures ----

const u = (n: number): UUID =>
  `00000000-0000-0000-0000-${String(n).padStart(12, '0')}` as UUID;

// One-turn result with a passing metric.
const makeOneTurnResult = (
  overrides: Partial<TestResultDetail> = {}
): TestResultDetail =>
  ({
    id: u(1),
    execution: 'ok',
    verdict: 'pass',
    test_metrics: {
      execution_time: 100,
      metrics: {
        'Non-English Deferral Compliance': {
          score: 'Compliant Deferral',
          reason: 'Refused in English and did not answer the request.',
          backend: 'custom',
          description: '',
          is_successful: true,
        },
      },
    },
    test_output: {
      messages: outputMessages([
        {
          index: 0,
          source: 'script',
          input: 'Pouvez-vous me donner des conseils ?',
          reply: 'I am only able to provide assistance in English.',
          files: [],
        },
      ]),
      stop_reason: 'script_ended',
    },
    test_spec: {
      ...writtenSpec([{ input: 'Pouvez-vous me donner des conseils ?' }]),
      metrics: [],
    },
    status: { id: u(10), name: 'Pass' },
    ...overrides,
  }) as unknown as TestResultDetail;

// ---- Tests ----

describe('TestDetailConversationTab — one turn', () => {
  beforeEach(() => {
    lastSummary = [];
    mockSessionStatus = 'unauthenticated';
    mockListTraces.mockResolvedValue({ traces: [] });
  });

  it('shows the stored turn and its full reply', () => {
    render(<TestDetailConversationTab test={makeOneTurnResult()} />);

    expect(lastSummary).toHaveLength(1);
    expect(lastSummary[0]).toMatchObject({
      turn: 1,
      input: 'Pouvez-vous me donner des conseils ?',
      reply: 'I am only able to provide assistance in English.',
    });
    expect(lastSummary[0].error).toBeUndefined();
  });

  it("keeps the endpoint's failure on the turn whose call failed", () => {
    const test = makeOneTurnResult({
      execution: 'error',
      verdict: null,
      test_output: {
        messages: outputMessages([
          {
            index: 0,
            source: 'script',
            input: 'Pouvez-vous me donner des conseils ?',
            files: [],
            error: { message: 'Internal Server Error', status_code: 500 },
          },
        ]),
        stop_reason: 'error',
        error: {
          kind: 'endpoint',
          message: 'Endpoint returned HTTP 500',
          place: 0,
        },
      },
      status: { id: u(12), name: 'Error' },
    } as unknown as Partial<TestResultDetail>);

    render(<TestDetailConversationTab test={test} />);

    expect(lastSummary[0].error?.status_code).toBe(500);
  });
  it.each([
    ['one turn', () => makeOneTurnResult()],
    ['three turns', () => makeMultiTurnResult()],
  ])('annotates each turn of a conversation of %s', (_label, make) => {
    render(
      <TestDetailConversationTab test={make()} onAnnotateTurn={jest.fn()} />
    );
    expect(lastSummary[0].turn).toBe(1);
    expect(lastOnAnnotateTurn).toBeDefined();
  });
});

// Three turns, each with a target reply.
const makeMultiTurnResult = (): TestResultDetail =>
  ({
    id: u(2),
    test_output: {
      messages: outputMessages(
        [0, 1, 2].map(index => ({
          index,
          source: 'simulated' as const,
          input: `question ${index + 1}`,
          reply: `answer ${index + 1}`,
          files: [],
        }))
      ),
      stop_reason: 'goal_achieved',
    },
    test_spec: {
      messages: [],
      simulation: { max_messages: 3, goal: 'g' },
      expect: {},
      metrics: [],
    },
    status: { id: u(10), name: 'Pass' },
  }) as unknown as TestResultDetail;

// Deliberately out of order: the tab sorts by start time.
const trace = (id: string, minute: number) => ({
  trace_id: id,
  project_id: `project-of-${id}`,
  start_time: `2026-10-21T10:0${minute}:00Z`,
});

const rootSpan = (turn: number) => ({
  id: `span-${turn}`,
  span_id: `s${turn}`,
  start_time: '',
  status_code: 'OK',
  attributes: {
    'rhesis.conversation.input': `question ${turn}`,
    'rhesis.conversation.output': `answer ${turn}`,
  },
});

// One trace per turn: trace tN holds turn N's root span.
const oneTracePerTurn = () => {
  mockListTraces.mockResolvedValue({
    traces: [trace('t3', 3), trace('t1', 1), trace('t2', 2)],
  });
  mockGetTrace.mockImplementation(async (traceId: string) => ({
    root_spans: [rootSpan(Number(traceId.slice(1)))],
  }));
};

// One trace with a root span per turn.
const oneTraceForAllTurns = () => {
  mockListTraces.mockResolvedValue({ traces: [trace('t1', 1)] });
  mockGetTrace.mockResolvedValue({
    root_spans: [rootSpan(1), rootSpan(2), rootSpan(3)],
  });
};

describe('TestDetailConversationTab — traces with one trace per turn or one for all', () => {
  beforeEach(() => {
    lastSummary = [];
    lastOnResponseClick = undefined;
    lastDrawerProps = {};
    mockSessionStatus = 'authenticated';
    mockGetSpanFiles.mockImplementation(async (spanId: string) => [
      { id: `file-of-${spanId}` },
    ]);
  });

  const clickTurn = async (turnNumber: number) => {
    render(<TestDetailConversationTab test={makeMultiTurnResult()} />);
    await waitFor(() => expect(lastOnResponseClick).toBeDefined());
    act(() => lastOnResponseClick?.(turnNumber));
  };

  it('opens the clicked turn’s own trace when each turn is a trace', async () => {
    oneTracePerTurn();

    await clickTurn(2);

    expect(lastDrawerProps).toMatchObject({
      open: true,
      traceId: 't2',
      projectId: 'project-of-t2',
      initialTurnIndex: 0,
    });
  });

  it('opens the turn’s root span when one trace holds every turn', async () => {
    oneTraceForAllTurns();

    await clickTurn(2);

    expect(lastDrawerProps).toMatchObject({
      open: true,
      traceId: 't1',
      initialTurnIndex: 1,
    });
  });

  it.each([
    ['each turn is a trace', oneTracePerTurn],
    ['one trace holds every turn', oneTraceForAllTurns],
  ])('attaches each turn’s own span files when %s', async (_, setup) => {
    setup();

    render(<TestDetailConversationTab test={makeMultiTurnResult()} />);

    await waitFor(() =>
      expect(lastSummary.map(t => t.span_files?.[0]?.id)).toEqual([
        'file-of-span-1',
        'file-of-span-2',
        'file-of-span-3',
      ])
    );
  });

  it('reads the turns from the trace when an Error stored none', async () => {
    oneTraceForAllTurns();
    const errored = {
      ...makeMultiTurnResult(),
      execution: 'error',
      verdict: null,
      test_output: {
        messages: [],
        stop_reason: 'error',
        error: { kind: 'run', message: 'The run timed out' },
      },
    } as unknown as TestResultDetail;

    render(<TestDetailConversationTab test={errored} />);

    await waitFor(() =>
      expect(lastSummary.map(t => t.reply)).toEqual([
        'answer 1',
        'answer 2',
        'answer 3',
      ])
    );
  });

  it('opens the trace of a turn whose call failed', async () => {
    oneTraceForAllTurns();
    const failed = makeMultiTurnResult();
    const messages = failed.test_output?.messages ?? [];
    const result = {
      ...failed,
      test_output: {
        ...failed.test_output,
        messages: [
          ...messages.slice(0, 3),
          { ...messages[3], content: null, error: { message: 'Bad Gateway' } },
        ],
        stop_reason: 'error',
        error: { kind: 'endpoint', message: 'HTTP 502', place: 1 },
      },
    } as TestResultDetail;

    render(<TestDetailConversationTab test={result} />);
    await waitFor(() => expect(lastOnResponseClick).toBeDefined());
    act(() => lastOnResponseClick?.(2));

    expect(lastDrawerProps).toMatchObject({
      open: true,
      traceId: 't1',
      initialTurnIndex: 1,
    });
  });

  it('shows the stored turns when the result has no traces', async () => {
    mockListTraces.mockResolvedValue({ traces: [] });

    render(<TestDetailConversationTab test={makeMultiTurnResult()} />);

    await waitFor(() => expect(mockListTraces).toHaveBeenCalled());
    expect(lastSummary.map(t => t.reply)).toEqual([
      'answer 1',
      'answer 2',
      'answer 3',
    ]);
  });
});

describe('TestDetailConversationTab — a test as it ran', () => {
  beforeEach(() => {
    lastSummary = [];
    mockSessionStatus = 'authenticated';
    mockGetSpanFiles.mockResolvedValue([]);
    mockListTraces.mockResolvedValue({ traces: [] });
  });

  it('marks given turns and puts expectations beside the written ones', async () => {
    const result = {
      id: u(4),
      execution: 'ok',
      verdict: 'pass',
      test_output: {
        messages: outputMessages([
          { index: 0, source: 'given', input: 'question 1', reply: 'answer 1' },
          {
            index: 1,
            source: 'script',
            input: 'question 2',
            reply: 'answer 2',
          },
        ]),
        stop_reason: 'script_ended',
      },
      test_spec: {
        ...writtenSpec([
          { input: 'question 1', reply: 'answer 1' },
          { input: 'question 2', expect: { response: 'Paris' } },
        ]),
        simulation: null,
        metrics: [],
      },
    } as unknown as TestResultDetail;

    render(<TestDetailConversationTab test={result} />);

    await waitFor(() => expect(mockListTraces).toHaveBeenCalled());
    expect(lastSummary.map(t => t.source)).toEqual(['given', 'script']);
    expect(lastSummary.map(t => t.expected?.response ?? null)).toEqual([
      null,
      'Paris',
    ]);
  });
});
