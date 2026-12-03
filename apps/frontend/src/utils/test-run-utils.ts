import { TestRunDetail } from '@/utils/api-client/interfaces/test-run';

/** Prefer execution start time; fall back to record timestamps. */
export function getTestRunDisplayTimestamp(
  testRun: Pick<TestRunDetail, 'created_at' | 'updated_at' | 'attributes'>
): string | undefined {
  const startedAt = testRun.attributes?.started_at;
  if (typeof startedAt === 'string' && startedAt) {
    return startedAt;
  }
  if (testRun.created_at) {
    return testRun.created_at;
  }
  if (testRun.updated_at) {
    return testRun.updated_at;
  }
  return undefined;
}

const asTagList = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((tag): tag is string => typeof tag === 'string')
    : [];

/** The tags a run filtered its tests by; empty when it ran every test. */
export function runTestsTagged(testRun: TestRunDetail): string[] {
  return asTagList(testRun.run_config?.tests_tagged);
}
