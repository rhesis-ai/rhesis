import { COMPARISON_VERDICT } from '@/constants/dev-sessions';
import type {
  ComparedMetric,
  RunCode,
} from '@/utils/api-client/interfaces/dev-session';

const SHORT_SHA = 7;

/** "0.83 USD"; small amounts keep enough digits to not read as zero. */
export function usd(value: number | null | undefined): string {
  const amount = value ?? 0;
  const digits = amount > 0 && amount < 0.01 ? 4 : 2;
  return `${amount.toFixed(digits)} USD`;
}

/** "0.83 of 5.00 USD", or what was spent when no budget is set. Nothing spent after a
 *  run means no call had a price: the agent and the checks made no priced model calls. */
export function budgetText(
  spent: number,
  budget: number | null,
  hasRuns = false
): string {
  const text =
    budget === null
      ? `${usd(spent)}, no budget set`
      : `${usd(spent).replace(' USD', '')} of ${Number(budget).toFixed(2)} USD`;
  return spent === 0 && hasRuns ? `${text}, no priced model calls` : text;
}

/** "under 1 min" for a run too quick to round to a minute. */
export const minutesText = (minutes: number) =>
  minutes < 1 ? 'under 1 min' : `${Math.round(minutes)} min`;

export const percent = (share: number) => `${Math.round(share * 100)}%`;

const points = (share: number) => {
  const value = Math.round(Math.abs(share) * 100);
  return `${value} ${value === 1 ? 'point' : 'points'}`;
};

/** One check's before and after, and what the noise band says about it. */
export function metricSentence(metric: ComparedMetric): string {
  const move = `${percent(metric.before)} to ${percent(metric.after)}.`;
  const band = `Unchanged code moves by up to ${points(metric.noise)}`;
  if (metric.verdict === COMPARISON_VERDICT.BETTER)
    return `${move} ${band}; this moved ${points(metric.delta)}, so it is better.`;
  if (metric.verdict === COMPARISON_VERDICT.WORSE)
    return `${move} ${band}; this moved ${points(metric.delta)}, so it is worse.`;
  if (metric.verdict === COMPARISON_VERDICT.TOO_FEW_TESTS)
    return `${move} Too few conversations matched to tell.`;
  return `${move} ${band}, so this can't be told apart from noise.`;
}

/** "4f2c1a9, 2 changed files", for the code a run ran on. */
export function codeText(code: RunCode | undefined): string {
  if (!code?.sha) return 'Code version not recorded';
  const sha = code.sha.slice(0, SHORT_SHA);
  const dirty = code.dirty_count ?? code.dirty?.length ?? 0;
  if (dirty === 0) return `${sha}, no uncommitted changes`;
  return `${sha}, ${dirty} changed ${dirty === 1 ? 'file' : 'files'}`;
}

export function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** The tab label with its count in parentheses, as every detail page shows it. */
export const counted = (label: string, count: number) => `${label} (${count})`;
