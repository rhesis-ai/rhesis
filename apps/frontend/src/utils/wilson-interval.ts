/** Standard normal quantile for a two-sided 95% interval. */
const Z_95 = 1.959964;

export interface ShareInterval {
  low: number;
  high: number;
}

/**
 * The 95% Wilson score interval for `successes` out of `total`, as shares from
 * 0 to 1, or null when there is nothing to compute it from.
 *
 * Wilson rather than the usual p ± z·SE because that one collapses to a single
 * point at 0% and 100%, which is where a small sample most needs an interval.
 */
export function wilsonInterval(
  successes: number,
  total: number
): ShareInterval | null {
  if (!(total > 0) || !(successes >= 0) || successes > total) return null;

  const share = successes / total;
  const z2 = Z_95 * Z_95;
  const scale = 1 + z2 / total;
  const centre = (share + z2 / (2 * total)) / scale;
  const halfWidth =
    (Z_95 / scale) *
    Math.sqrt((share * (1 - share)) / total + z2 / (4 * total * total));

  return {
    // Exact at the ends, where floating point would land just off 0 or 1.
    low: successes === 0 ? 0 : centre - halfWidth,
    high: successes === total ? 1 : centre + halfWidth,
  };
}

/**
 * A share as a whole percent that reads 0 or 100 only when it is exactly that:
 * 399 of 400 is 99, not 100.
 */
export function toWholePercent(share: number): number {
  if (share <= 0) return 0;
  if (share >= 1) return 100;
  return Math.min(99, Math.max(1, Math.round(share * 100)));
}

/** "likely 64% to 95%", with non-breaking spaces so it wraps as one piece. */
export function likelyRange({ low, high }: ShareInterval): string {
  return `likely ${toWholePercent(low)}% to ${toWholePercent(high)}%`.replaceAll(
    ' ',
    '\u00a0'
  );
}
