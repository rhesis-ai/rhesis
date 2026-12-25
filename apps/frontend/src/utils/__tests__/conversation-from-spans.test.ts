import {
  firstRootOf,
  conversationToMessages,
  reconstructConversationFromSpans,
  conversationRootSpans,
  traceMetricsFromSpans,
  turnChecksFromSpans,
  turnToMessages,
} from '@/utils/conversation-from-spans';
import { withExpectations } from '@/utils/test-output';
import { turnVerdict } from '@/utils/result-checks';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';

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

  it("puts each written reply's expectations beside it, and none on simulated ones", () => {
    const turns = reconstructConversationFromSpans([
      stampedSpan('given'),
      stampedSpan('script'),
      stampedSpan('simulated'),
    ]);
    const joined = withExpectations(turns, {
      messages: [
        { role: 'user', content: 'hi' },
        { role: 'assistant', content: 'hello' },
        { role: 'user', content: 'and?' },
      ],
      expect: { replies: [{}, { response: 'more' }] },
    });
    expect(joined.map(t => [t.source, t.expected?.response ?? null])).toEqual([
      ['given', null],
      ['script', 'more'],
      ['simulated', null],
    ]);
  });
});
