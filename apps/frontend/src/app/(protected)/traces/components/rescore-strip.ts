import type { CellState } from '@/app/(protected)/test-runs/[identifier]/components/summary/verdict-model';

/** One metric's verdicts so far, by the name the job reports them under. */
export interface MetricProgress {
  name: string;
  passed: number;
  failed: number;
}

/**
 * One cell per trace for a metric's strip.
 *
 * The job reports counts, not a verdict per trace, so the decided cells carry the right
 * number of passes and failures spread evenly rather than claiming cell *i* is trace *i*.
 * `inFlight` cells after them show what is being judged right now.
 */
export function rescoreCells(
  total: number,
  progress: MetricProgress,
  inFlight: number
): CellState[] {
  const decided = Math.min(progress.passed + progress.failed, total);
  const failed = Math.min(progress.failed, decided);
  const judging = Math.min(inFlight, Math.max(total - decided, 0));
  return Array.from({ length: total }, (_cell, index) => {
    if (index < decided) {
      // Evenly spread, so a strip never reads as "all the failures came first".
      const before = Math.floor((index * failed) / decided);
      const upTo = Math.floor(((index + 1) * failed) / decided);
      return upTo > before ? 'failed' : 'passed';
    }
    return index < decided + judging ? 'evaluating' : 'pending';
  });
}

/** What a strip says for a screen reader. */
export function describeRescoreStrip(
  total: number,
  progress: MetricProgress
): string {
  const decided = progress.passed + progress.failed;
  return (
    `${progress.name}: ${decided} of ${total} traces judged, ` +
    `${progress.passed} passed, ${progress.failed} failed`
  );
}
