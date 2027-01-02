import type { ExpectedToolCall } from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

/** A sentence in pieces; `name` pieces stand out. */
export type Fact = Array<string | { name: string }>;

// The header is an overview. The tabs hold the rest.
const MAX_FACTS = 2;

/** What a metric said about one trial, a person's verdict included; null without one. */
function verdictOf(result: TestResultDetail, metric: string): boolean | null {
  const value = result.test_metrics?.metrics?.[metric];
  // An errored metric is stored as unsuccessful, and a person's verdict keeps the error.
  if (!value || value.not_applicable || (value.error && !value.override)) {
    return null;
  }
  return value.is_successful ?? null;
}

/** In how many of the trials it judged a metric passed. */
export function metricCounts(trials: TestResultDetail[], metric: string) {
  const verdicts = trials
    .map(one => verdictOf(one, metric))
    .filter(verdict => verdict !== null);
  return { passed: verdicts.filter(Boolean).length, judged: verdicts.length };
}

/** Whether a metric passed for a test: one failed trial fails it. Null without a verdict. */
export function metricPassed(
  trials: TestResultDetail[],
  metric: string
): boolean | null {
  if (trials.length === 1) {
    return trials[0].test_metrics?.metrics?.[metric]?.is_successful ?? null;
  }
  const { passed, judged } = metricCounts(trials, metric);
  return judged ? passed === judged : null;
}

/** The metrics that did not say the same about every trial. */
export function metricFacts(
  trials: TestResultDetail[],
  shown: TestResultDetail
): Fact[] {
  const names = new Set(
    trials.flatMap(one => Object.keys(one.test_metrics?.metrics ?? {}))
  );
  const facts: Fact[] = [];
  for (const name of names) {
    const { passed, judged } = metricCounts(trials, name);
    if (passed === 0 || passed === judged) continue;
    const here = verdictOf(shown, name);
    const alike = here ? passed : judged - passed;
    if (here !== null && alike === 1 && judged > 2) {
      facts.push([
        'Only in this trial: ',
        { name },
        here ? ' passed.' : ' failed.',
      ]);
    } else {
      facts.push([{ name }, ` passed in ${passed} of ${judged} trials.`]);
    }
  }
  return facts.slice(0, MAX_FACTS);
}

export const times = (count: number) =>
  count === 1 ? 'once' : count === 2 ? 'twice' : `${count} times`;

/** How the trials' tool calls differ or, when they don't, what every trial called. */
export function toolFacts(calls: ExpectedToolCall[][], shown: number): Fact[] {
  const counts = calls.map(ofTrial => {
    const count = new Map<string, number>();
    for (const { name } of ofTrial) count.set(name, (count.get(name) ?? 0) + 1);
    return count;
  });
  const differing: Fact[] = [];
  const same: Fact[] = [];
  for (const name of new Set(calls.flat().map(call => call.name))) {
    const perTrial = counts.map(count => count.get(name) ?? 0);
    const here = perTrial[shown];
    const callers = perTrial.filter(count => count > 0).length;
    if (perTrial.every(count => count === here)) {
      same.push(['Every trial called ', { name }, ` ${times(here)}.`]);
    } else if (here > 0 && callers === 1) {
      differing.push(['Only this trial called ', { name }, '.']);
    } else if (here === 0 && callers === perTrial.length - 1) {
      differing.push(['Only this trial did not call ', { name }, '.']);
    } else if (callers < perTrial.length) {
      differing.push([
        { name },
        ` was called in ${callers} of ${perTrial.length} trials.`,
      ]);
    } else {
      differing.push([
        { name },
        ` was called ${times(here)} in this trial, and ${Math.min(...perTrial)} to ${Math.max(...perTrial)} times across the trials.`,
      ]);
    }
  }
  return (differing.length > 0 ? differing : same).slice(0, MAX_FACTS);
}
