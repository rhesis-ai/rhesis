import type { ExecutionMetric } from '@/utils/api-client/interfaces/test-configuration';
import type { EndpointReport } from '@/utils/api-client/interfaces/endpoint';
import { TARGET_AVAILABILITY } from '@/constants/endpoint-report';
import type { SelectedMetric } from './run-drawer-types';

/** A chosen metric as a request sends it; only a re-score sends its own target. */
export function requestMetric(
  m: SelectedMetric,
  withTarget: boolean
): ExecutionMetric {
  return {
    id: m.id,
    name: m.name,
    ...(withTarget && m.target ? { target: m.target } : {}),
  };
}

export const plural = (count: number, word: string) =>
  `${count} ${word}${count === 1 ? '' : 's'}`;

/** What a batch will actually start, once the sets with nothing to run are left
 * out. Sets and runs are different counts, and mixing them reads right at one
 * experiment and wrong at two: three empty sets over two experiments leave no
 * runs, not three. */
export function runsAfterEmptySets(
  setCount: number,
  emptySetCount: number,
  runsPerSet: number
): { sets: number; runs: number } {
  const sets = Math.max(setCount - emptySetCount, 0);
  return { sets, runs: sets * runsPerSet };
}

/** Joins the parts of a section's one-line summary, skipping empty ones. */
export const summaryOf = (...parts: (string | false | null | undefined)[]) =>
  parts.filter(Boolean).join(' · ');

/**
 * For each chosen metric whose target the endpoint's settings rule out, what to say under
 * it: "Refund policy can't be judged on Support REST. Map tool_calls ...". The run still
 * goes ahead; those results come back not applicable.
 */
export function unjudgeableNotes(
  metrics: SelectedMetric[],
  report: EndpointReport | undefined,
  endpointName: string | undefined
): Record<string, string> {
  const notes: Record<string, string> = {};
  if (!report) return notes;
  for (const metric of metrics) {
    const on = metric.target?.on ?? metric.savedTarget;
    const entry = report.targets?.find(t => t.on === on);
    if (entry?.availability !== TARGET_AVAILABILITY.NOT_POSSIBLE) continue;
    const where = endpointName ? ` on ${endpointName}` : '';
    notes[metric.id] =
      `${metric.name} can't be judged${where}. ${entry.hint ?? ''}`.trim();
  }
  return notes;
}
