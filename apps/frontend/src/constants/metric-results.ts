/**
 * Stored metric result vocabulary. Mirrors `MetricResultSource`, `MetricResultLevel` and
 * `SpanVerdict` in the backend's `app/constants.py`; keep them in sync.
 */

export const RESULT_SOURCE = {
  TEST: 'test',
  TRACE: 'trace',
} as const;
export type ResultSource = (typeof RESULT_SOURCE)[keyof typeof RESULT_SOURCE];

export const RESULT_LEVEL = {
  /** A metric's combined verdict. */
  METRIC: 'metric',
  /** One span or turn the metric judged. */
  UNIT: 'unit',
} as const;
export type ResultLevel = (typeof RESULT_LEVEL)[keyof typeof RESULT_LEVEL];

export const RESULT_VERDICT = {
  PASS: 'pass',
  FAIL: 'fail',
  NOT_APPLICABLE: 'not_applicable',
  INCONCLUSIVE: 'inconclusive',
} as const;
export type ResultVerdict =
  (typeof RESULT_VERDICT)[keyof typeof RESULT_VERDICT];

/** Worse verdicts rank higher; a span's badge shows its worst, as the backend's does. */
export const RESULT_VERDICT_RANK: Record<ResultVerdict, number> = {
  not_applicable: 0,
  pass: 1,
  inconclusive: 2,
  fail: 3,
};

export const RESULT_VERDICT_LABEL: Record<ResultVerdict, string> = {
  pass: 'Passed',
  fail: 'Failed',
  not_applicable: 'Not applicable',
  inconclusive: 'Inconclusive',
};

/** A result's verdict from its two stored flags. */
export function resultVerdictOf(
  isSuccessful: boolean | null | undefined,
  notApplicable?: boolean | null
): ResultVerdict {
  if (notApplicable) return RESULT_VERDICT.NOT_APPLICABLE;
  if (isSuccessful == null) return RESULT_VERDICT.INCONCLUSIVE;
  return isSuccessful ? RESULT_VERDICT.PASS : RESULT_VERDICT.FAIL;
}

/** The worse of two verdicts. */
export function worseVerdict(
  a: ResultVerdict | undefined,
  b: ResultVerdict
): ResultVerdict {
  return a && RESULT_VERDICT_RANK[a] >= RESULT_VERDICT_RANK[b] ? a : b;
}
