/** Pass rates for a group of test runs and how they compare with an earlier group. */

import { runPassRate } from '@/constants/outcomes';
import type {
  BatchTotals,
  TestRunBatchRun,
} from '@/utils/api-client/interfaces/test-run-batch';

/**
 * Pass rate (0-100) of the results so far, or null when nothing was judged.
 * An errored result counts as failed, as in `runPassRate`.
 */
export function totalsRate(totals: BatchTotals): number | null {
  return runPassRate(totals);
}

/** Results that passed, failed or errored: the pass rate's denominator. */
export function judged(totals: BatchTotals): number {
  return totals.passed + totals.failed + totals.errors;
}

/** Change in percentage points, or null when either side has no rate. */
export function rateDelta(
  current: number | null,
  baseline: number | null
): number | null {
  if (current === null || baseline === null) return null;
  return current - baseline;
}

/** "+3.5 pts", "-2.0 pts" or "No change": the sign is in the text, not only the colour. */
export function formatDelta(delta: number): string {
  const rounded = Math.round(delta * 10) / 10;
  if (rounded === 0) return 'No change';
  return `${rounded > 0 ? '+' : '-'}${Math.abs(rounded).toFixed(1)} pts`;
}

export function formatRate(rate: number | null): string {
  return rate === null ? '—' : `${rate.toFixed(1)}%`;
}

/** Runs of the same test set and version are compared with each other. */
export function pairKey(run: TestRunBatchRun): string {
  return `${run.test_set?.id ?? run.id}|${run.version ?? ''}`;
}

export interface PairedRun {
  run: TestRunBatchRun;
  /** The matching run in the baseline group, or null when it has none. */
  baseline: TestRunBatchRun | null;
  rate: number | null;
  baselineRate: number | null;
  delta: number | null;
}

export interface BatchComparison {
  rows: PairedRun[];
  /** Baseline runs whose test set and version are not in this group. */
  baselineOnly: TestRunBatchRun[];
}

/** Pair each run with the baseline run of the same test set and version. */
export function pairRuns(
  runs: TestRunBatchRun[],
  baselineRuns: TestRunBatchRun[] | null
): BatchComparison {
  const unmatched = new Map<string, TestRunBatchRun[]>();
  for (const run of baselineRuns ?? []) {
    const key = pairKey(run);
    unmatched.set(key, [...(unmatched.get(key) ?? []), run]);
  }

  const rows = runs.map(run => {
    const queue = unmatched.get(pairKey(run));
    const baseline = queue?.shift() ?? null;
    const rate = totalsRate(run.totals);
    const baselineRate = baseline ? totalsRate(baseline.totals) : null;
    return {
      run,
      baseline,
      rate,
      baselineRate,
      delta: rateDelta(rate, baselineRate),
    };
  });

  return { rows, baselineOnly: [...unmatched.values()].flat() };
}
