/**
 * Frontend outcome vocabulary mirror.
 *
 * Mirrors the two source-of-truth axes in the backend's
 * `apps/backend/src/rhesis/backend/app/outcomes.py`: `Execution` (did we
 * obtain a usable observation?) and `Verdict` (given it ran, did it meet its
 * criteria?). Both a test result and a trace carry this pair, already
 * accounting for any human review, so nothing on the client needs to
 * re-derive pass/fail from raw metrics.
 *
 * Not a classifier: `outcomeOf` is a lossless, mechanical fold with no
 * synonym lists and no fallback guessing. Keep it in sync when the backend
 * enum changes; do not add branches or heuristics here -- that logic belongs
 * server-side.
 */

export type Execution = 'not_run' | 'running' | 'ok' | 'error' | 'cancelled';
export type Verdict = 'pass' | 'fail' | 'inconclusive';

export type Outcome =
  | 'pass'
  | 'fail'
  | 'inconclusive'
  | 'error'
  | 'cancelled'
  | 'pending';

/** Anything carrying the backend's outcome pair: a test result or a trace. */
export interface HasOutcome {
  execution: Execution;
  verdict: Verdict | null;
}

/**
 * Project (execution, verdict) down to the one value a component renders.
 * Mirrors `outcomes.py`'s `outcome_of` exactly, including its invariant:
 * `verdict` only matters when `execution === 'ok'`.
 */
export function outcomeOf(
  execution: Execution,
  verdict: Verdict | null
): Outcome {
  if (execution === 'ok') {
    return verdict ?? 'pending';
  }
  if (execution === 'error') return 'error';
  if (execution === 'cancelled') return 'cancelled';
  return 'pending'; // not_run, running
}

/**
 * The display vocabulary for status chips. Four values, matching the
 * backend's `TestResultStatus` enum (constants.py) -- `Inconclusive` is a
 * real bucket, not a flavour of error: it means the metric ran and
 * legitimately has no pass/fail verdict to give (a score with no
 * threshold). The verdict grid already renders it distinctly as `scored`.
 */
export type TestResultStatus = 'Pass' | 'Fail' | 'Error' | 'Inconclusive';

const DISPLAY_STATUS: Record<Outcome, TestResultStatus> = {
  pass: 'Pass',
  fail: 'Fail',
  inconclusive: 'Inconclusive',
  error: 'Error',
  // A persisted row never actually reaches these -- nothing writes a
  // cancelled or still-pending result -- but the projection must be total.
  cancelled: 'Error',
  pending: 'Error',
};

/** The chip status for an entity carrying the backend outcome pair. */
export function displayStatusOf(entity: HasOutcome): TestResultStatus {
  return DISPLAY_STATUS[outcomeOf(entity.execution, entity.verdict)];
}

/** Past-tense label matching a display status. */
export const STATUS_LABEL: Record<TestResultStatus, string> = {
  Pass: 'Passed',
  Fail: 'Failed',
  Error: 'Error',
  Inconclusive: 'Inconclusive',
};

/** What a metric, or a result, with nothing to judge says instead of a verdict. */
export const NOT_APPLICABLE_LABEL = 'Not applicable';

/**
 * "Every metric passed", for the one case the backend genuinely cannot
 * answer: a single **turn** within a multi-turn trace. A turn is finer than
 * anything the server stores an outcome for (a Trace row carries the
 * combined turn + conversation verdict, not a per-turn one), so this rule
 * has to live on the client.
 *
 * Use this ONLY for per-turn or per-metric-group summaries. For anything
 * that has an `execution`/`verdict` pair -- a test result, a trace -- use
 * `displayStatusOf` instead; re-deriving there is what this whole module
 * exists to prevent.
 *
 * Note this is deliberately weaker than the backend's `classify_metrics`:
 * it has no notion of a crashed metric or an inconclusive one, because a
 * turn summary has nowhere to render those. Empty means false, not "pass
 * by default".
 */
export function allMetricsPassed(
  metrics: Array<{ is_successful?: boolean | null }>
): boolean {
  return metrics.length > 0 && metrics.every(m => m.is_successful === true);
}

/**
 * A metric results map without the metrics whose target matched nothing in
 * the trace. Like the backend's `classify_metrics`, nothing counts them as
 * passed or failed.
 */
export function applicableMetrics<T extends { not_applicable?: boolean }>(
  metrics: Record<string, T> | null | undefined
): Record<string, T> {
  return Object.fromEntries(
    Object.entries(metrics ?? {}).filter(
      ([, metric]) => !metric?.not_applicable
    )
  );
}

interface JudgedMetric {
  is_successful?: boolean | null;
  not_applicable?: boolean;
  override?: {
    original_value?: boolean | null;
    original_not_applicable?: boolean;
  };
}

/**
 * The metrics as they scored, before any person's verdict. One that had nothing
 * to judge is left out, whatever a person said since.
 */
export function automatedMetrics<T extends JudgedMetric>(
  metrics: Record<string, T> | null | undefined
): Record<string, T> {
  return Object.fromEntries(
    Object.entries(applicableMetrics(metrics))
      .filter(([, metric]) => !metric?.override?.original_not_applicable)
      .map(([name, metric]) => [
        name,
        metric?.override
          ? { ...metric, is_successful: metric.override.original_value ?? null }
          : metric,
      ])
  );
}

/** Each metric's own verdict, before any person's; null when it gave none. */
export function automatedVerdicts(
  metrics: Record<string, JudgedMetric> | null | undefined
): (boolean | null)[] {
  return Object.values(automatedMetrics(metrics)).map(
    metric => metric?.is_successful ?? null
  );
}

/**
 * What verdicts add up to, like the backend's `classify_metrics`: a failure
 * wins, then a metric that reached no verdict, then a pass. Null without any.
 */
export function statusOfVerdicts(
  verdicts: (boolean | null)[]
): TestResultStatus | null {
  if (verdicts.length === 0) return null;
  if (verdicts.includes(false)) return 'Fail';
  return verdicts.includes(null) ? 'Inconclusive' : 'Pass';
}

// ---------------------------------------------------------------------------
// Pass rate
// ---------------------------------------------------------------------------

/**
 * The one pass-rate formula, as a percentage (0-100), or null when there is
 * nothing to rate.
 *
 * The denominator is what the caller passes as failed plus passed. Over
 * metric verdicts that leaves errored, inconclusive and unrun subjects out;
 * over whole runs use `runPassRate`, which counts an errored test as failed.
 *
 * Returns null (not 0) for an empty denominator so callers must decide how
 * "no data" renders instead of showing a misleading 0%.
 */
export function passRate(passed: number, failed: number): number | null {
  const resolved = passed + failed;
  if (resolved <= 0) return null;
  return (passed / resolved) * 100;
}

/**
 * A whole run's pass rate, from its list stats. An errored test counts as
 * failed, matching the run detail page's pass rate (the backend's
 * `kpis.pass_rate`), so a run with errors never shows 100% in a list.
 * Cancelled tests are reported apart from `errors` and left out.
 */
/** `runPassRate` over a list of results, for views that hold the rows. */
export function resultsPassRate(results: HasOutcome[]): number | null {
  let passed = 0;
  let failed = 0;
  for (const result of results) {
    const outcome = outcomeOf(result.execution, result.verdict);
    if (outcome === 'pass') passed += 1;
    else if (outcome === 'fail' || outcome === 'error') failed += 1;
  }
  return passRate(passed, failed);
}

export function runPassRate(
  stats: { passed: number; failed?: number; errors?: number } | null | undefined
): number | null {
  if (!stats) return null;
  return passRate(stats.passed, (stats.failed ?? 0) + (stats.errors ?? 0));
}

// ---------------------------------------------------------------------------
// Pass-rate banding
// ---------------------------------------------------------------------------

export type ReviewBand = 'ok' | 'watch' | 'review';

export interface ReviewBandInfo {
  band: ReviewBand;
  label: string;
  colorKey: 'success' | 'warning' | 'error';
}

/**
 * The single pass-rate colour scale. Previously three scales disagreed
 * (100/70 here, 70/40 on the insights summary bar, 80 on the history tab),
 * two of them on the same page, so the same rate could be green in one
 * widget and red in the next.
 */
export function getReviewBand(passRateValue: number): ReviewBandInfo {
  if (passRateValue >= 100) {
    return { band: 'ok', label: 'OK', colorKey: 'success' };
  }
  if (passRateValue >= 70) {
    return { band: 'watch', label: 'Watch', colorKey: 'warning' };
  }
  return { band: 'review', label: 'Needs Review', colorKey: 'error' };
}
