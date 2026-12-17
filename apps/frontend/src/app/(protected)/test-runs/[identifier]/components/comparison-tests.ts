import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { getEffectiveTestResultStatus } from '@/utils/test-result-status';

export type TestChange = 'improved' | 'regressed' | 'unchanged';

export interface RunsOfTest {
  passed: number;
  total: number;
}

/** One test of the set, with every result its repeats produced on each side. */
export interface ComparisonTest {
  id: string;
  /** The first result of the test in each run, shown in the row and the drawer. */
  current: TestResultDetail;
  baseline?: TestResultDetail;
  currentRuns: RunsOfTest;
  baselineRuns?: RunsOfTest;
  /** Undefined when the baseline did not play this test. */
  change?: TestChange;
}

interface Group extends RunsOfTest {
  first: TestResultDetail;
}

const passed = (result: TestResultDetail) =>
  getEffectiveTestResultStatus(result) === 'Pass';

// The backend compare matches tests by test id, so a test repeated three times is one test.
const keyOf = (result: TestResultDetail) =>
  String(result.test_id ?? result.prompt_id ?? result.id);

function groupByTest(results: TestResultDetail[]): Map<string, Group> {
  const groups = new Map<string, Group>();
  for (const result of results) {
    const key = keyOf(result);
    const group = groups.get(key) ?? { first: result, passed: 0, total: 0 };
    group.total += 1;
    if (passed(result)) group.passed += 1;
    groups.set(key, group);
  }
  return groups;
}

// The verdict's rule (FAILING_SHARE in the backend's dev_run/compare.py), so these counts match
// its "now passing": a test fails when under half its runs pass.
const FAILING_SHARE = 0.5;

const failing = ({ passed: p, total }: RunsOfTest) => p / total < FAILING_SHARE;

function changeOf(current: RunsOfTest, baseline: RunsOfTest): TestChange {
  if (failing(baseline) && !failing(current)) return 'improved';
  if (!failing(baseline) && failing(current)) return 'regressed';
  return 'unchanged';
}

const runsOf = ({ passed: p, total }: Group): RunsOfTest => ({
  passed: p,
  total,
});

export function buildComparisonTests(
  current: TestResultDetail[],
  baseline: TestResultDetail[]
): ComparisonTest[] {
  const before = groupByTest(baseline);
  return [...groupByTest(current).entries()].map(([key, now]) => {
    const then = before.get(key);
    return {
      id: now.first.id,
      current: now.first,
      baseline: then?.first,
      currentRuns: runsOf(now),
      baselineRuns: then ? runsOf(then) : undefined,
      change: then ? changeOf(now, then) : undefined,
    };
  });
}

/** Counts over the tests both runs played. */
export function countChanges(
  tests: ComparisonTest[]
): Record<TestChange, number> {
  const counts: Record<TestChange, number> = {
    improved: 0,
    regressed: 0,
    unchanged: 0,
  };
  for (const test of tests) {
    if (test.change) counts[test.change] += 1;
  }
  return counts;
}

/** "2 of 3 runs passed", only when the test was repeated. */
export function runsLabel(runs?: RunsOfTest): string | null {
  if (!runs || runs.total < 2) return null;
  return `${runs.passed} of ${runs.total} runs passed`;
}
