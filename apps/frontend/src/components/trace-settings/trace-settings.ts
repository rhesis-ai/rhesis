/** Retention and evaluation sampling choices, shared by the organization and project settings. */

/** Days a retention can be set to. Shorter than 3 and a conversation could go before it is judged. */
export const RETENTION_DAY_OPTIONS = [3, 7, 14, 30, 90, 180, 365] as const;

/** Shares of traces evaluation sampling can be set to. */
export const SAMPLING_RATE_OPTIONS = [1, 0.5, 0.25, 0.1, 0.01] as const;

/** The project attributes the backend reads these from. */
export const TRACE_RETENTION_DAYS_KEY = 'trace_retention_days';
export const TRACE_SAMPLING_RATE_KEY = 'trace_sampling_rate';

/** The select's value for "inherit", since a select cannot hold `null`. */
export const INHERIT = '';

export function formatDays(days: number): string {
  return days === 1 ? '1 day' : `${days} days`;
}

export function formatRate(rate: number): string {
  return `${Math.round(rate * 1000) / 10}%`;
}

/** What a retention of `days` means, `null` being keep forever. */
export function describeRetention(days: number | null): string {
  return days === null ? 'Kept until deleted' : formatDays(days);
}

/** The shortest of the windows that are set, `null` when none is: keep forever. */
export function shortestRetention(
  ...windows: (number | null | undefined)[]
): number | null {
  const set = windows.filter(
    (days): days is number => typeof days === 'number'
  );
  return set.length ? Math.min(...set) : null;
}

/**
 * Retention choices up to `ceiling`, without the one inheriting already gives, plus
 * the stored value if it is not one of them.
 */
export function retentionChoices(
  ceiling: number | null,
  inherited: number | null,
  stored: number | null
): number[] {
  const choices = RETENTION_DAY_OPTIONS.filter(
    days => (ceiling === null || days <= ceiling) && days !== inherited
  ) as number[];
  if (stored !== null && !choices.includes(stored)) choices.push(stored);
  return choices.sort((a, b) => a - b);
}

/** Sampling choices, plus the stored rate if it is not one of them. */
export function samplingChoices(
  stored: number | null,
  includeEvery: boolean
): number[] {
  const choices = SAMPLING_RATE_OPTIONS.filter(
    rate => includeEvery || rate < 1
  ) as number[];
  if (stored !== null && !choices.includes(stored)) choices.push(stored);
  return choices.sort((a, b) => b - a);
}

/** A positive number stored in project attributes or settings, else `null`. */
export function positiveNumber(raw: unknown): number | null {
  const value = typeof raw === 'string' ? Number(raw) : raw;
  return typeof value === 'number' && Number.isFinite(value) && value > 0
    ? value
    : null;
}
