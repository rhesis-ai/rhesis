import type { ExecutionMetric } from '@/utils/api-client/interfaces/test-configuration';
import type { SelectedMetric } from './run-drawer-types';

/** A chosen metric as a request sends it; only a re-score sends its own target. */
export function requestMetric(
  m: SelectedMetric,
  withTarget: boolean
): ExecutionMetric {
  return {
    id: m.id,
    name: m.name,
    ...(withTarget && m.target ? { target: { on: m.target } } : {}),
  };
}

export const plural = (count: number, word: string) =>
  `${count} ${word}${count === 1 ? '' : 's'}`;

/** Joins the parts of a section's one-line summary, skipping empty ones. */
export const summaryOf = (...parts: (string | false | null | undefined)[]) =>
  parts.filter(Boolean).join(' · ');
