import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { formatDate } from '@/utils/date';

export const RESCORE_COPY = {
  PREFIX: 'Re-score of',
  UNNAMED_RUN: 'a test run',
  PRODUCTION: 'production traces',
  VIEW_RUN: 'View run',
} as const;

export interface RunRescoreOrigin {
  label: string;
  /** What was judged again, without the prefix: for a field already labelled with it. */
  what: string;
  /** Null for production traces, which have no run to open. */
  href: string | null;
}

/** What a re-score judged again; null for a run that called its endpoint. */
export function rescoreOf(run: TestRunDetail): RunRescoreOrigin | null {
  const rescore = run.run_config?.rescore;
  if (!rescore) return null;
  const source = run.rescore_source;
  if (source) {
    return origin(
      source.name || RESCORE_COPY.UNNAMED_RUN,
      `/test-runs/${source.id}`
    );
  }
  const window = rescore.window ?? {};
  const span = [
    window.from ? `from ${formatDate(window.from)}` : null,
    window.to ? `to ${formatDate(window.to)}` : null,
  ]
    .filter(Boolean)
    .join(' ');
  const parts = [
    RESCORE_COPY.PRODUCTION,
    window.trace_ids?.length ? `${window.trace_ids.length} chosen` : span,
    window.environment ? `in ${window.environment}` : null,
  ].filter(Boolean);
  return origin(parts.join(', '), null);
}

function origin(what: string, href: string | null): RunRescoreOrigin {
  return { label: `${RESCORE_COPY.PREFIX} ${what}`, what, href };
}
