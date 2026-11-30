import type { FileResponse } from '@/utils/api-client/interfaces/file';
import type { ConversationMessage } from '@/utils/api-client/interfaces/tests';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import type {
  ConversationTurn,
  MetricResult,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import { applicableMetrics } from '@/constants/outcomes';
import {
  RESULT_VERDICT_RANK,
  resultVerdictOf,
} from '@/constants/metric-results';
import { metricChecks, type TurnChecks } from '@/utils/result-checks';

/** Root spans that carry conversation text: the conversation's turns, in order. */
function isTurnRoot(span: SpanNode): boolean {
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
 * The root span holding the trace's conversation results: the first root, by start time
 * then id, that has them. Copies an older release wrote onto later spans are ignored, so
 * they show once.
 */
export function conversationRootOf(
  rootSpans: SpanNode[]
): SpanNode | undefined {
  return [...rootSpans]
    .sort(byStartThenId)
    .find(s => s.trace_metrics?.conversation_metrics?.metrics);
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
    conversationRootOf(rootSpans)?.trace_metrics?.conversation_metrics?.metrics;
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

/**
 * Whether this test result is a multi-turn conversation (test-set type or
 * per-result output shape).
 */
export function isMultiTurnTestResult(
  test: TestResultDetail,
  testSetType?: string
): boolean {
  if (testSetType?.toLowerCase().includes('multi-turn')) return true;
  if ((test.test_output?.conversation_summary?.length ?? 0) > 0) return true;
  if (test.test_output?.goal_evaluation) return true;
  if (test.test_output?.test_configuration?.goal) return true;
  return false;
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
  }));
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

/**
 * Resolve conversation turns for a test result: prefer stored summary, else spans.
 */
export function resolveConversationSummary(
  test: TestResultDetail,
  rootSpans: SpanNode[],
  spanFiles: FileResponse[][]
): ConversationTurn[] {
  const stored = test.test_output?.conversation_summary ?? [];
  const base =
    stored.length > 0 ? stored : reconstructConversationFromSpans(rootSpans);
  return mergeSpanFilesIntoConversation(base, spanFiles);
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
