import {
  applicableMetrics,
  STATUS_LABEL,
  type TestResultStatus,
} from '@/constants/outcomes';
import { RESULT_LEVEL, RESULT_VERDICT } from '@/constants/metric-results';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import { conversationRootOf } from '@/utils/conversation-from-spans';

type MetricEntry = {
  is_successful?: boolean | null;
  not_applicable?: boolean;
  override?: { original_value?: boolean };
};

/**
 * The verdicts of the metrics stored on the span and of the units judged on it. Conversation
 * results count on the trace's first root only, not on a copy an older release left on
 * another span.
 */
function spanVerdicts(
  span: SpanNode,
  rootSpans: SpanNode[]
): (boolean | null)[] {
  const sections =
    conversationRootOf(rootSpans)?.span_id === span.span_id
      ? (['turn_metrics', 'conversation_metrics'] as const)
      : (['turn_metrics'] as const);
  const verdicts: (boolean | null)[] = [];
  for (const section of sections) {
    const metrics = applicableMetrics(
      span.trace_metrics?.[section]?.metrics as
        | Record<string, MetricEntry>
        | undefined
    );
    for (const metric of Object.values(metrics)) {
      verdicts.push(
        metric.override?.original_value ?? metric.is_successful ?? null
      );
    }
  }
  // A child span carries no trace_metrics; what judged it are the units on it, the same
  // rows its badge is drawn from.
  for (const row of span.metric_results ?? []) {
    if (
      row.level !== RESULT_LEVEL.UNIT ||
      row.unit_span_id !== span.span_id ||
      row.verdict === RESULT_VERDICT.NOT_APPLICABLE
    ) {
      continue;
    }
    verdicts.push(row.is_successful ?? null);
  }
  return verdicts;
}

/**
 * The automated verdict for a span: its turn and conversation metrics plus the units
 * judged on it.
 *
 * Deliberately the automated result and not the span's current outcome: it
 * sits beside the human verdict so the difference is visible, and
 * `displayStatusOf` already folds the annotation in, which would make the two
 * sides always agree. Each metric is read at `override.original_value` when an
 * annotation has already flipped it.
 *
 * Like the backend's `classify_metrics`, a failure wins, then an inconclusive
 * metric, then a pass. An inconclusive metric is neither passed nor failed, so
 * `count` is passed out of the metrics that reached a verdict, and is left out
 * when none did.
 */
export function automatedVerdictFor(span: SpanNode, rootSpans: SpanNode[]) {
  const verdicts = spanVerdicts(span, rootSpans);
  // Nothing judged the span, so there is no automated verdict to show or to conflict with.
  if (verdicts.length === 0) return null;

  const passed = verdicts.filter(v => v === true).length;
  const failed = verdicts.filter(v => v === false).length;
  const decided = passed + failed;
  const status: TestResultStatus =
    failed > 0 ? 'Fail' : decided < verdicts.length ? 'Inconclusive' : 'Pass';
  return {
    status,
    passed: status === 'Pass',
    label: STATUS_LABEL[status],
    count: decided > 0 ? `${passed}/${decided}` : undefined,
    failed,
  };
}
