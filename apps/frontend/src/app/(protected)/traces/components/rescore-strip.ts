import type { CellState } from '@/app/(protected)/test-runs/[identifier]/components/summary/verdict-model';

/** One metric's results so far, by the name the job reports them under. */
export interface MetricProgress {
  name: string;
  passed: number;
  failed: number;
  /** Traces it could judge no part of because it errored. */
  error: number;
  /** Traces it found nothing to judge on. */
  notApplicable: number;
  /** Traces it finished on without a pass or a fail. */
  noVerdict: number;
}

/** Turns `count` of the passed cells into `state`, evenly spread over them. */
function spread(cells: CellState[], state: CellState, count: number): void {
  const free = cells.flatMap((cell, index) =>
    cell === 'passed' ? [index] : []
  );
  const placed = Math.min(count, free.length);
  free.forEach((cellIndex, index) => {
    const before = Math.floor((index * placed) / free.length);
    const upTo = Math.floor(((index + 1) * placed) / free.length);
    if (upTo > before) cells[cellIndex] = state;
  });
}

/**
 * One cell per trace for a metric's strip.
 *
 * The job reports counts, not a verdict per trace, so the decided cells carry the right
 * number of each result spread evenly rather than claiming cell *i* is trace *i*.
 * `inFlight` cells after them show what is being judged right now.
 */
export function rescoreCells(
  total: number,
  progress: MetricProgress,
  inFlight: number
): CellState[] {
  const { passed, failed, error, notApplicable, noVerdict } = progress;
  const decided = Math.min(
    passed + failed + error + notApplicable + noVerdict,
    total
  );
  const judging = Math.min(inFlight, Math.max(total - decided, 0));
  const cells = Array.from({ length: decided }, (): CellState => 'passed');
  // Evenly spread, so a strip never reads as "all the failures came first".
  spread(cells, 'failed', failed);
  spread(cells, 'error', error);
  spread(cells, 'na', notApplicable);
  spread(cells, 'scored', noVerdict);
  return cells.concat(
    Array.from({ length: total - decided }, (_cell, index) =>
      index < judging ? 'evaluating' : 'pending'
    )
  );
}

/** The traces a metric neither passed nor failed, by why; empty when there are none. */
export function describeUnjudged(progress: MetricProgress): string {
  const { error, notApplicable, noVerdict } = progress;
  return (
    (error ? `, ${error} errored` : '') +
    (notApplicable ? `, ${notApplicable} not applicable` : '') +
    (noVerdict ? `, ${noVerdict} inconclusive` : '')
  );
}

/** What a strip says for a screen reader. */
export function describeRescoreStrip(
  total: number,
  progress: MetricProgress
): string {
  const decided = progress.passed + progress.failed;
  return (
    `${progress.name}: ${decided} of ${total} traces judged, ` +
    `${progress.passed} passed, ${progress.failed} failed` +
    describeUnjudged(progress)
  );
}
