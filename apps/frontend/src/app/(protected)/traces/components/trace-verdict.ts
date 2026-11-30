import {
  applicableMetrics,
  STATUS_LABEL,
  type TestResultStatus,
} from '@/constants/outcomes';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';

type MetricEntry = {
  is_successful?: boolean | null;
  not_applicable?: boolean;
  override?: { original_value?: boolean };
};

const SECTIONS = ['turn_metrics', 'conversation_metrics'] as const;

/**
 * The automated verdict for a span, counted across both metric sections.
 *
 * Deliberately the automated result and not the span's current outcome: it
 * sits beside the human verdict so the difference is visible, and
 * `displayStatusOf` already folds the annotation in, which would make the two
 * sides always agree. Each metric is read at `override.original_value` when an
 * annotation has already flipped it.
 *
 * Like the backend's `classify_metrics`, a failure wins, then an inconclusive
 * metric, then a pass. An inconclusive metric is neither passed nor failed, so
 * `count` is passed out of the metrics that reached a verdict.
 */
export function automatedVerdictFor(span: SpanNode) {
  const traceMetrics = span.trace_metrics;
  if (!traceMetrics) return null;

  let passed = 0;
  let failed = 0;
  let inconclusive = 0;
  for (const section of SECTIONS) {
    const metrics = applicableMetrics(
      traceMetrics[section]?.metrics as Record<string, MetricEntry> | undefined
    );
    for (const metric of Object.values(metrics)) {
      const verdict = metric.override?.original_value ?? metric.is_successful;
      if (verdict == null) inconclusive++;
      else if (verdict) passed++;
      else failed++;
    }
  }

  // No metric ran, so there is no automated verdict to show or to conflict with.
  if (passed + failed + inconclusive === 0) return null;
  const status: TestResultStatus =
    failed > 0 ? 'Fail' : inconclusive > 0 ? 'Inconclusive' : 'Pass';
  return {
    status,
    passed: status === 'Pass',
    label: STATUS_LABEL[status],
    count: `${passed}/${passed + failed}`,
    failed,
  };
}
