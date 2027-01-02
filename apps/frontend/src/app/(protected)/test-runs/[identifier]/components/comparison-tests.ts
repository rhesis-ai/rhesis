import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { getEffectiveTestResultStatus } from '@/utils/test-result-status';

/** `unclear` when a side has only errors or inconclusive results. */
export type TestChange = 'improved' | 'regressed' | 'unchanged' | 'unclear';

export interface RunsOfTest {
  passed: number;
  /** Results that passed or failed, as the verdict counts them. */
  total: number;
  /** Errors and inconclusive results. */
  other: number;
}

/** One test of the set, with every result its repeats produced on each side. */
export interface ComparisonTest {
  id: string;
  /** A result that shows how the test went in each run. */
  current: TestResultDetail;
  baseline?: TestResultDetail;
  /** Every try on each side, in the order they ran. */
  currentResults: TestResultDetail[];
  baselineResults: TestResultDetail[];
  currentRuns: RunsOfTest;
  baselineRuns?: RunsOfTest;
  /** Undefined when the baseline did not play this test. */
  change?: TestChange;
}

interface Group extends RunsOfTest {
  results: TestResultDetail[];
}

const passed = (result: TestResultDetail) =>
  getEffectiveTestResultStatus(result) === 'Pass';

// The backend compare matches tests by test id, so a test repeated three times is one test.
const keyOf = (result: TestResultDetail) =>
  String(result.test_id ?? result.prompt_id ?? result.id);

const inOrder = (results: TestResultDetail[]) =>
  [...results].sort(
    (a, b) =>
      (a.repeat_index ?? 0) - (b.repeat_index ?? 0) ||
      (a.created_at ?? '').localeCompare(b.created_at ?? '')
  );

function groupByTest(results: TestResultDetail[]): Map<string, Group> {
  const groups = new Map<string, Group>();
  for (const result of results) {
    const key = keyOf(result);
    const group = groups.get(key) ?? {
      results: [],
      passed: 0,
      total: 0,
      other: 0,
    };
    const status = getEffectiveTestResultStatus(result);
    group.results.push(result);
    if (status === 'Pass') group.passed += 1;
    if (status === 'Pass' || status === 'Fail') group.total += 1;
    else group.other += 1;
    groups.set(key, group);
  }
  // The server sends the newest first.
  for (const group of groups.values()) group.results = inOrder(group.results);
  return groups;
}

// The verdict's rule (FAILING_SHARE in the backend's dev_run/compare.py), so these counts match
// its "now passing": a test fails when under half its runs pass.
const FAILING_SHARE = 0.5;

const failing = ({ passed: p, total }: RunsOfTest) => p / total < FAILING_SHARE;

/** A failing result when the test fails, a passing one when it passes. */
function typicalOf({ results, ...runs }: Group): TestResultDetail {
  const wanted = failing(runs) ? 'Fail' : 'Pass';
  return (
    results.find(r => getEffectiveTestResultStatus(r) === wanted) ?? results[0]
  );
}

function changeOf(current: RunsOfTest, baseline: RunsOfTest): TestChange {
  if (!current.total || !baseline.total) return 'unclear';
  if (failing(baseline) && !failing(current)) return 'improved';
  if (!failing(baseline) && failing(current)) return 'regressed';
  return 'unchanged';
}

// What got worse is what the reader came for.
const ORDER: TestChange[] = ['regressed', 'improved', 'unclear', 'unchanged'];
const rank = ({ change }: ComparisonTest) =>
  change ? ORDER.indexOf(change) : ORDER.length;

const runsOf = ({ passed: p, total, other }: Group): RunsOfTest => ({
  passed: p,
  total,
  other,
});

export function buildComparisonTests(
  current: TestResultDetail[],
  baseline: TestResultDetail[]
): ComparisonTest[] {
  const before = groupByTest(baseline);
  const tests = [...groupByTest(current).entries()].map(([key, now]) => {
    const then = before.get(key);
    return {
      id: now.results[0].id,
      current: typicalOf(now),
      baseline: then && typicalOf(then),
      currentResults: now.results,
      baselineResults: then?.results ?? [],
      currentRuns: runsOf(now),
      baselineRuns: then ? runsOf(then) : undefined,
      change: then ? changeOf(now, then) : undefined,
    };
  });
  return tests.sort((a, b) => rank(a) - rank(b));
}

/** The test of `resultId`, showing that result beside one the baseline passed. */
export function exampleOf(
  resultId: string,
  tests: ComparisonTest[]
): ComparisonTest | undefined {
  for (const test of tests) {
    const shown = test.currentResults.find(({ id }) => id === resultId);
    if (!shown) continue;
    const before = test.baselineResults.find(passed);
    return { ...test, current: shown, baseline: before ?? test.baseline };
  }
  return undefined;
}

/** Counts over the tests both runs played. */
export function countChanges(
  tests: ComparisonTest[]
): Record<TestChange, number> {
  const counts: Record<TestChange, number> = {
    improved: 0,
    regressed: 0,
    unchanged: 0,
    unclear: 0,
  };
  for (const test of tests) {
    if (test.change) counts[test.change] += 1;
  }
  return counts;
}
