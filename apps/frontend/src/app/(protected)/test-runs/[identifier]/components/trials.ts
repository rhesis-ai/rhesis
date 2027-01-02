import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  getEffectiveTestResultStatus,
  settlingTrial,
} from '@/utils/test-result-status';

/** The trial that shows how the test went. */
export const shownTrial = (trials: TestResultDetail[]) =>
  settlingTrial(trials, getEffectiveTestResultStatus);

/** Whether some trials passed and others failed. */
export function isMixed(trials: TestResultDetail[]): boolean {
  const statuses = trials.map(getEffectiveTestResultStatus);
  return statuses.includes('Pass') && statuses.includes('Fail');
}

export const countPassed = (trials: TestResultDetail[]) =>
  trials.filter(one => getEffectiveTestResultStatus(one) === 'Pass').length;

/** "Trial 2" is the second of a test's trials. */
export const trialNumber = (
  trials: TestResultDetail[],
  shown: TestResultDetail
) => trials.findIndex(one => one.id === shown.id) + 1;

/** Comments or tasks on any of the trials. */
export const countOf = (trials: TestResultDetail[], of: 'comments' | 'tasks') =>
  trials.reduce((sum, one) => sum + (one.counts?.[of] ?? 0), 0);

/** Test id to its trials by `trial_index`, without results that a retried write replaced. */
export function trialsByTest(results: TestResultDetail[]) {
  const byTest = new Map<string, Map<number, TestResultDetail>>();
  for (const result of results) {
    if (!result.test_id) continue;
    const trials = byTest.get(result.test_id) ?? new Map();
    const index = result.trial_index ?? 0;
    const known = trials.get(index);
    if (!known || (result.created_at ?? '') > (known.created_at ?? '')) {
      trials.set(index, result);
    }
    byTest.set(result.test_id, trials);
  }
  return byTest;
}

/**
 * The run's results, one group per test that it played several times, its trials in order.
 * Any other result is a group of its own, so a run without trials reads as it always did.
 */
export function groupTrials(results: TestResultDetail[]): TestResultDetail[][] {
  const byTest = trialsByTest(results);
  const groups: TestResultDetail[][] = [];
  const grouped = new Set<string>();
  for (const result of results) {
    const trials = result.test_id ? byTest.get(result.test_id) : undefined;
    if (!result.test_id || !trials || trials.size < 2) {
      groups.push([result]);
    } else if (!grouped.has(result.test_id)) {
      grouped.add(result.test_id);
      groups.push([...trials].sort(([a], [b]) => a - b).map(([, one]) => one));
    }
  }
  return groups;
}
