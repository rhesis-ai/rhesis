import type { FileResponse } from '@/utils/api-client/interfaces/file';
import type { ConversationMessage } from '@/utils/api-client/interfaces/tests';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import type {
  ConversationTurn,
  MetricResult,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import {
  TURN_ATTRIBUTE,
  TURN_SOURCE,
  type TestSpec,
  type TurnSource,
} from '@/utils/api-client/interfaces/test-spec';
import { isGiven } from '@/utils/test-spec';
import { applicableMetrics } from '@/constants/outcomes';
import {
  RESULT_VERDICT_RANK,
  resultVerdictOf,
} from '@/constants/metric-results';
import { metricChecks, type TurnChecks } from '@/utils/result-checks';

/** Root spans that carry conversation text: the conversation's turns, in order. */
export function isTurnRoot(span: SpanNode): boolean {
  return !!(
    span.attributes?.['rhesis.conversation.input'] ||
    span.attributes?.['rhesis.conversation.output']
  );
}

/** Each turn's own metrics, by turn number (1 for the first), numbered as the turns are. */
function turnMetricsByTurn(
  rootSpans: SpanNode[]
): [number, Record<string, MetricResult>][] {
  return rootSpans
    .filter(isTurnRoot)
    .map((span, i) => [i + 1, span.trace_metrics?.turn_metrics?.metrics ?? {}]);
}

function verdictRank(result: MetricResult): number {
  return RESULT_VERDICT_RANK[
    resultVerdictOf(result.is_successful, result.not_applicable)
  ];
}

/** A span's start as [milliseconds, the microseconds below them], so no precision is lost. */
function startKey(span: SpanNode): [number, number] {
  const fraction = /\.(\d+)/.exec(span.start_time)?.[1] ?? '';
  return [
    Date.parse(span.start_time),
    Number(fraction.padEnd(6, '0').slice(3, 6)),
  ];
}

/** Earliest first, then by row id, as the backend picks a trace's first root. */
function byStartThenId(a: SpanNode, b: SpanNode): number {
  const [aMs, aMicros] = startKey(a);
  const [bMs, bMicros] = startKey(b);
  if (aMs !== bMs) return aMs - bMs;
  if (aMicros !== bMicros) return aMicros - bMicros;
  const [aId, bId] = [a.id ?? '', b.id ?? ''];
  return aId < bId ? -1 : aId > bId ? 1 : 0;
}

/**
 * The trace's first root, by start time then id, as the backend picks it. It is the one
 * home of the conversation results: a copy left on another span never shows, even when
 * the first root has none yet.
 */
export function firstRootOf(rootSpans: SpanNode[]): SpanNode | undefined {
  return [...rootSpans].sort(byStartThenId)[0];
}

/**
 * A trace's turn and conversation metrics in one map, as ConversationHistory takes them.
 * Every turn's metrics count: a metric run on each turn keeps its worst turn's result and
 * cites the turns it failed on. The conversation ones win on a name clash, as in the trace
 * metrics tab.
 */
export function traceMetricsFromSpans(
  rootSpans: SpanNode[]
): Record<string, MetricResult> {
  const turns: Record<string, MetricResult> = {};
  const failedOn: Record<string, number[]> = {};
  const roots = rootSpans.filter(isTurnRoot);
  // Without conversation text the roots aren't turns, but their results still count.
  const numbered: [number | undefined, SpanNode][] =
    roots.length > 0
      ? roots.map((span, i) => [i + 1, span])
      : rootSpans.map(span => [undefined, span]);
  for (const [turn, span] of numbered) {
    const metrics = span.trace_metrics?.turn_metrics?.metrics ?? {};
    for (const [name, result] of Object.entries(metrics)) {
      if (turn !== undefined && result.is_successful === false) {
        failedOn[name] = [...(failedOn[name] ?? []), turn];
      }
      if (!turns[name] || verdictRank(result) > verdictRank(turns[name])) {
        turns[name] = result;
      }
    }
  }
  for (const [name, failed] of Object.entries(failedOn)) {
    turns[name] = {
      ...turns[name],
      relevant_turns: turns[name].relevant_turns ?? failed,
    };
  }
  const conversation =
    firstRootOf(rootSpans)?.trace_metrics?.conversation_metrics?.metrics;
  return { ...turns, ...(conversation ?? {}) };
}

/**
 * A production conversation's per-turn checks: each turn's own metrics, judged on the
 * turn's root span. Not applicable metrics are left out, as for the trace's verdict.
 */
export function turnChecksFromSpans(rootSpans: SpanNode[]): TurnChecks {
  const byTurn: TurnChecks = new Map();
  for (const [turn, metrics] of turnMetricsByTurn(rootSpans)) {
    const checks = metricChecks(applicableMetrics(metrics)).map(check => ({
      ...check,
      key: `${check.key}-turn-${turn}`,
      relevantTurns: [turn],
    }));
    if (checks.length > 0) byTurn.set(turn, checks);
  }
  return byTurn;
}

export interface TurnTraceTarget {
  traceId: string;
  projectId: string;
  /** Root span to select inside the trace. */
  rootIndex: number;
}

/**
 * A conversation's turns as root spans, from traces already sorted by start time: turn n is
 * entry n-1. Covers one trace per turn and one trace holding every turn alike. Spans carry no
 * turn number, so order is the only thing to match on.
 */
export function conversationRootSpans(
  traces: { traceId: string; projectId: string; rootSpans: SpanNode[] }[]
): { spans: SpanNode[]; targets: TurnTraceTarget[] } {
  const spans: SpanNode[] = [];
  const targets: TurnTraceTarget[] = [];
  for (const { traceId, projectId, rootSpans } of traces) {
    rootSpans.forEach((span, rootIndex) => {
      spans.push(span);
      targets.push({ traceId, projectId, rootIndex });
    });
  }
  return { spans, targets };
}

const TURN_SOURCES: readonly string[] = Object.values(TURN_SOURCE);

/** Who wrote the turn, as the executor stamps it on the turn's root span. */
function turnSourceOf(span: SpanNode): TurnSource | undefined {
  const source = span.attributes?.[TURN_ATTRIBUTE.SOURCE];
  return TURN_SOURCES.includes(String(source))
    ? (source as TurnSource)
    : undefined;
}

/**
 * Reconstruct conversation turns from trace span attributes when
 * test_output.conversation_summary is missing (same fallback as traces UI).
 */
export function reconstructConversationFromSpans(
  rootSpans: SpanNode[]
): ConversationTurn[] {
  return rootSpans.filter(isTurnRoot).map((span, i) => ({
    turn: i + 1,
    timestamp: span.start_time,
    penelope_message: String(
      span.attributes['rhesis.conversation.input'] || ''
    ),
    target_response: String(
      span.attributes['rhesis.conversation.output'] || ''
    ),
    penelope_reasoning: '',
    session_id: span.span_id,
    // Whether the call itself went through; metric verdicts reach the turns as findings.
    success: span.status_code !== 'ERROR',
    source: turnSourceOf(span),
  }));
}

/** A turn's source: its root span's stamp, else given or script from the written turn. */
export function withSources(
  conversation: ConversationTurn[],
  rootSpans: SpanNode[],
  spec: Pick<TestSpec, 'turns'>
): ConversationTurn[] {
  const stamped = new Map<number, TurnSource>();
  for (const span of rootSpans) {
    const place = span.attributes?.[TURN_ATTRIBUTE.INDEX];
    const source = turnSourceOf(span);
    if (source && place !== null && place !== undefined && place !== '') {
      stamped.set(Number(place), source);
    }
  }
  return conversation.map((turn, i) => {
    const written = spec.turns[i];
    const source =
      turn.source ??
      stamped.get(i) ??
      (written && (isGiven(written) ? TURN_SOURCE.GIVEN : TURN_SOURCE.SCRIPT));
    return source ? { ...turn, source } : turn;
  });
}

/**
 * Each written turn's expectations next to what happened, matched by place. Turns past
 * the written ones were simulated and expected nothing of their own.
 */
export function withExpectations(
  conversation: ConversationTurn[],
  spec: Pick<TestSpec, 'turns'>
): ConversationTurn[] {
  return conversation.map((turn, i) => {
    const written = spec.turns[i];
    if (!written) return turn;
    return { ...turn, expected: isGiven(written) ? null : written.expect };
  });
}

export function mergeSpanFilesIntoConversation(
  conversation: ConversationTurn[],
  spanFiles: FileResponse[][]
): ConversationTurn[] {
  if (spanFiles.length === 0) return conversation;
  return conversation.map((turn, i) => ({
    ...turn,
    penelope_files: spanFiles[i] ?? [],
  }));
}

/** A result's turns: the stored summary when there is one, else the trace's turns with what each expected. */
export function resolveConversationSummary(
  test: TestResultDetail,
  rootSpans: SpanNode[],
  spanFiles: FileResponse[][],
  spec: Pick<TestSpec, 'turns'>
): ConversationTurn[] {
  const stored = test.test_output?.conversation_summary ?? [];
  // A stored summary holds the written turns by place, then any simulated ones.
  const turns =
    stored.length > 0
      ? withSources(stored, rootSpans, spec)
      : reconstructConversationFromSpans(rootSpans);
  return withExpectations(
    mergeSpanFilesIntoConversation(turns, spanFiles),
    spec
  );
}

/** The turns sent to the endpoint, by number: every turn but given history. */
export function sentTurnNumbers(
  turns: Pick<ConversationTurn, 'turn' | 'source'>[]
): number[] {
  return turns.filter(t => t.source !== TURN_SOURCE.GIVEN).map(t => t.turn);
}

/** How many of a result's shown turns were sent, so a check citing all of them names none. */
export function sentTurnCount(
  summary: ConversationTurn[],
  spec: Pick<TestSpec, 'turns'>
): number {
  return sentTurnNumbers(
    withSources(summary, [], spec).filter(
      t => t.penelope_message || t.target_response
    )
  ).length;
}

/**
 * A turn as the user/assistant pair the test-extraction endpoint takes. Empty sides are
 * dropped, so a turn that errored before the target replied still yields its user message.
 */
export function turnToMessages(turn: ConversationTurn): ConversationMessage[] {
  const messages: ConversationMessage[] = [];
  if (turn.penelope_message?.trim()) {
    messages.push({ role: 'user', content: turn.penelope_message });
  }
  if (turn.target_response?.trim()) {
    messages.push({ role: 'assistant', content: turn.target_response });
  }
  return messages;
}

/** Every turn of a conversation, in order, as extraction-endpoint messages. */
export function conversationToMessages(
  turns: ConversationTurn[]
): ConversationMessage[] {
  return turns.flatMap(turnToMessages);
}
