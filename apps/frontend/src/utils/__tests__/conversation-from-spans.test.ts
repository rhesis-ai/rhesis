import {
  firstRootOf,
  conversationToMessages,
  isSingleReply,
  lastReply,
  reconstructConversationFromSpans,
  sentTurnCount,
  sentTurnNumbers,
  conversationRootSpans,
  traceMetricsFromSpans,
  turnChecksFromSpans,
  turnToMessages,
  turnsOfResult,
  withExpectations,
} from '@/utils/conversation-from-spans';
import outputs from '../../../../../tests/fixtures/test_outputs.json';
import { turnVerdict } from '@/utils/result-checks';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import type {
  TestOutput,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';

const span = (overrides: Partial<SpanNode>): SpanNode =>
  ({
    span_id: 's',
    start_time: '2026-09-29T10:00:00Z',
    status_code: 'OK',
    attributes: {
      'rhesis.conversation.input': 'hi',
      'rhesis.conversation.output': 'hello',
    },
    ...overrides,
  }) as unknown as SpanNode;

describe('conversation from spans', () => {
  const traceMetrics = (tone: boolean | null, redFlag = false) =>
    ({
      turn_metrics: { metrics: { Tone: { is_successful: tone } } },
      conversation_metrics: {
        metrics: { 'Red Flag Escalation': { is_successful: redFlag } },
      },
    }) as unknown as SpanNode['trace_metrics'];

  it('marks a turn failed only when its own call failed', () => {
    const turns = reconstructConversationFromSpans([
      span({ trace_metrics: traceMetrics(false) }),
      span({ status_code: 'ERROR', status_message: 'Timed out' }),
    ]);
    expect(turns.map(t => t.error?.message)).toEqual([undefined, 'Timed out']);
    expect(turns.map(t => [t.index, t.turn])).toEqual([
      [0, 1],
      [1, 2],
    ]);
  });

  it('returns turn and conversation metrics together', () => {
    const metrics = traceMetricsFromSpans([
      span({ trace_metrics: traceMetrics(false) }),
    ]);
    expect(Object.keys(metrics)).toEqual(['Tone', 'Red Flag Escalation']);
  });

  it("reads every turn's metrics, not only the first root's", () => {
    const metrics = traceMetricsFromSpans([
      span({ span_id: 't1', trace_metrics: traceMetrics(true) }),
      span({ span_id: 't2', trace_metrics: traceMetrics(null) }),
      span({ span_id: 't3', trace_metrics: traceMetrics(false) }),
    ]);
    // A failure on a later turn is not hidden by the first turn's pass.
    expect(metrics.Tone.is_successful).toBe(false);
    expect(metrics.Tone.relevant_turns).toEqual([3]);
  });

  it('keeps an inconclusive turn over passing ones', () => {
    const metrics = traceMetricsFromSpans([
      span({ span_id: 't1', trace_metrics: traceMetrics(true) }),
      span({ span_id: 't2', trace_metrics: traceMetrics(null) }),
    ]);
    expect(metrics.Tone.is_successful).toBeNull();
    expect(metrics.Tone.relevant_turns).toBeUndefined();
  });

  it("colours each production turn from that turn's own metrics", () => {
    const byTurn = turnChecksFromSpans([
      span({ span_id: 't1', trace_metrics: traceMetrics(true, false) }),
      span({ span_id: 't2', trace_metrics: traceMetrics(false, false) }),
      span({ span_id: 't3' }),
    ]);
    expect(turnVerdict(byTurn, 1)).toBe('Pass');
    expect(turnVerdict(byTurn, 2)).toBe('Fail');
    // No metric ran on turn 3; the failed conversation metric doesn't colour it.
    expect(turnVerdict(byTurn, 3)).toBeUndefined();
    expect(byTurn.get(1)?.map(c => c.label)).toEqual(['Tone']);
  });
});

describe('conversation to extraction messages', () => {
  const turns = reconstructConversationFromSpans([
    span({
      attributes: {
        'rhesis.conversation.input': 'Berlin to Paris?',
        'rhesis.conversation.output': 'Try Air France.',
      },
    } as Partial<SpanNode>),
    span({
      attributes: { 'rhesis.conversation.input': 'And to New York?' },
    } as Partial<SpanNode>),
  ]);

  it('pairs each turn as a user then assistant message', () => {
    expect(turnToMessages(turns[0])).toEqual([
      { role: 'user', content: 'Berlin to Paris?' },
      { role: 'assistant', content: 'Try Air France.' },
    ]);
  });

  it('drops the side of a turn that has no text', () => {
    expect(turnToMessages(turns[1])).toEqual([
      { role: 'user', content: 'And to New York?' },
    ]);
  });

  it('keeps every turn in order for the whole conversation', () => {
    expect(conversationToMessages(turns).map(m => m.content)).toEqual([
      'Berlin to Paris?',
      'Try Air France.',
      'And to New York?',
    ]);
  });
});

describe('firstRootOf', () => {
  const holding = (overrides: Partial<SpanNode>) =>
    span({
      trace_metrics: {
        conversation_metrics: { metrics: { Goal: { is_successful: true } } },
      } as unknown as SpanNode['trace_metrics'],
      ...overrides,
    });

  it('picks the earliest root, whatever order the roots come in', () => {
    const later = holding({
      span_id: 'later',
      start_time: '2026-09-29T10:00:01Z',
    });
    const first = holding({
      span_id: 'first',
      start_time: '2026-09-29T10:00:00Z',
    });
    expect(firstRootOf([later, first])?.span_id).toBe('first');
  });

  it('reads the microseconds below the millisecond', () => {
    const later = holding({
      span_id: 'later',
      start_time: '2026-09-29T10:00:00.000200Z',
    });
    const first = holding({
      span_id: 'first',
      start_time: '2026-09-29T10:00:00.000100Z',
    });
    expect(firstRootOf([later, first])?.span_id).toBe('first');
  });

  it('breaks a tie on start time by row id, as the backend does', () => {
    const b = holding({ span_id: 'b', id: 'bbbb' });
    const a = holding({ span_id: 'a', id: 'aaaa' });
    expect(firstRootOf([b, a])?.span_id).toBe('a');
  });

  it('keeps the first root even when only a later root has the results', () => {
    const first = span({
      span_id: 'first',
      start_time: '2026-09-29T09:00:00Z',
    });
    const later = holding({ span_id: 'later' });
    expect(firstRootOf([later, first])?.span_id).toBe('first');
  });

  it('shows no conversation results when the first root has none', () => {
    const first = span({
      span_id: 'first',
      start_time: '2026-09-29T09:00:00Z',
    });
    const later = holding({ span_id: 'later' });
    expect(traceMetricsFromSpans([later, first])).not.toHaveProperty('Goal');
  });
});

describe('conversation root spans', () => {
  const root = (id: string) => span({ span_id: id });

  it('makes each trace a turn when each turn is its own trace', () => {
    const { spans, targets } = conversationRootSpans([
      { traceId: 't1', projectId: 'p1', rootSpans: [root('a')] },
      { traceId: 't2', projectId: 'p2', rootSpans: [root('b')] },
    ]);
    expect(spans.map(s => s.span_id)).toEqual(['a', 'b']);
    expect(targets).toEqual([
      { traceId: 't1', projectId: 'p1', rootIndex: 0 },
      { traceId: 't2', projectId: 'p2', rootIndex: 0 },
    ]);
  });

  it('makes each root span a turn when one trace holds every turn', () => {
    const { spans, targets } = conversationRootSpans([
      { traceId: 't1', projectId: 'p1', rootSpans: [root('a'), root('b')] },
    ]);
    expect(spans.map(s => s.span_id)).toEqual(['a', 'b']);
    expect(targets).toEqual([
      { traceId: 't1', projectId: 'p1', rootIndex: 0 },
      { traceId: 't1', projectId: 'p1', rootIndex: 1 },
    ]);
  });

  it('has no turns without traces', () => {
    expect(conversationRootSpans([])).toEqual({ spans: [], targets: [] });
  });
});

describe('turns as the test ran them', () => {
  it('reads who wrote each turn from its root span', () => {
    const turns = reconstructConversationFromSpans([
      span({
        attributes: {
          'rhesis.conversation.input': 'a',
          'rhesis.turn.source': 'given',
        },
      }),
      span({
        attributes: {
          'rhesis.conversation.input': 'b',
          'rhesis.turn.source': 'nonsense',
        },
      }),
    ]);
    expect(turns.map(t => t.source)).toEqual(['given', undefined]);
  });

  const stampedSpan = (source: string) =>
    span({
      attributes: {
        'rhesis.conversation.input': 'hi',
        'rhesis.turn.source': source,
      },
    });

  it("puts each written turn's expectations beside it, and none on simulated ones", () => {
    const turns = reconstructConversationFromSpans([
      stampedSpan('given'),
      stampedSpan('script'),
      stampedSpan('simulated'),
    ]);
    const joined = withExpectations(turns, {
      turns: [
        { input: 'hi', reply: 'hello', files: [], expect: {} },
        { input: 'and?', files: [], expect: { response: 'more' } },
      ],
    });
    expect(joined.map(t => [t.source, t.expected?.response ?? null])).toEqual([
      ['given', null],
      ['script', 'more'],
      ['simulated', null],
    ]);
  });
});

describe("a result's stored turns", () => {
  const OUTPUTS = outputs as unknown as Record<string, TestOutput>;
  const result = (output: TestOutput, spec?: TestResultDetail['test_spec']) =>
    ({ test_output: output, test_spec: spec }) as TestResultDetail;

  it('numbers turns from 1 and keeps their source and texts', () => {
    const turns = turnsOfResult(result(OUTPUTS.given_history_output));
    expect(turns.map(t => [t.turn, t.source, t.input, t.reply])).toEqual([
      [
        1,
        'given',
        "I'd like to change my delivery address.",
        "Sure, what's the new one?",
      ],
      [2, 'given', '12 Rue de Rivoli, Paris.', 'Done. Anything else?'],
      [3, 'script', 'Where will my parcel go?', 'To 12 Rue de Rivoli, Paris.'],
    ]);
  });

  it("puts span files and each written turn's expectations on its turn", () => {
    const file = { id: 'f1', filename: 'receipt.pdf' };
    const turns = turnsOfResult(
      result(OUTPUTS.simulated_output, {
        turns: [
          { input: 'My order arrived broken.', expect: { response: 'Sorry' } },
        ],
        simulation: { max_turns: 5 },
        expect: { goal: 'Get a refund' },
        metrics: [],
      }),
      [[file as never], [], []]
    );
    expect(turns.map(t => t.span_files?.length)).toEqual([1, 0, 0]);
    expect(turns.map(t => t.expected?.response ?? null)).toEqual([
      'Sorry',
      null,
      null,
    ]);
    expect(turns[1].reasoning).toBe('Give the order number to move forward.');
  });

  it('keeps a failed turn and its error', () => {
    const turns = turnsOfResult(result(OUTPUTS.failed_turn_output));
    expect(turns[1].reply).toBeUndefined();
    expect(turns[1].error?.status_code).toBe(500);
  });

  it('has no turns for a test that was not run', () => {
    expect(turnsOfResult(result(OUTPUTS.not_run_output))).toEqual([]);
  });

  it('counts only the turns sent to the endpoint', () => {
    expect(sentTurnCount(OUTPUTS.given_history_output)).toBe(1);
    expect(sentTurnCount(OUTPUTS.simulated_output)).toBe(3);
    expect(sentTurnCount(undefined)).toBe(0);
    expect(
      sentTurnNumbers(turnsOfResult(result(OUTPUTS.given_history_output)))
    ).toEqual([3]);
  });

  it('reads one sent turn as a single reply', () => {
    expect(isSingleReply(OUTPUTS.one_turn_output)).toBe(true);
    expect(isSingleReply(OUTPUTS.script_output)).toBe(false);
    expect(isSingleReply(OUTPUTS.not_run_output)).toBe(false);
  });

  it("answers with the last sent turn's reply", () => {
    expect(lastReply(OUTPUTS.simulated_output)).toBe('Refund started.');
    expect(lastReply(OUTPUTS.failed_turn_output)).toBe('Which order?');
    expect(lastReply(OUTPUTS.not_run_output)).toBeUndefined();
  });
});
