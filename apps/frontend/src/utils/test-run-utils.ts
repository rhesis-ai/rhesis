import { TestRunsClient } from '@/utils/api-client/test-runs-client';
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

interface PollForTestRunOptions {
  /** Maximum number of polling attempts (default: 10) */
  maxAttempts?: number;
  /** Initial delay in milliseconds before first attempt (default: 500) */
  initialDelay?: number;
  /** Whether to enable exponential backoff (default: true) */
  exponentialBackoff?: boolean;
}

/**
 * Polls for a test run created by a test configuration execution.
 * Uses exponential backoff to handle the delay between test configuration
 * execution and test run creation by the worker.
 *
 * @param testRunsClient - The TestRunsClient instance to use for API calls
 * @param testConfigurationId - The ID of the test configuration
 * @param options - Optional polling configuration
 * @returns The test run if found, or null if not found after all attempts
 */
export async function pollForTestRun(
  testRunsClient: TestRunsClient,
  testConfigurationId: string,
  options: PollForTestRunOptions = {}
): Promise<TestRunDetail | null> {
  const {
    maxAttempts = 10,
    initialDelay = 500,
    exponentialBackoff = true,
  } = options;

  for (let attempt = 0; attempt < maxAttempts; attempt++) {
    // Calculate delay with exponential backoff: 500ms, 1s, 2s, 4s, etc.
    const delay = exponentialBackoff
      ? initialDelay * Math.pow(2, attempt)
      : initialDelay;

    // Wait before attempting (skip delay on first attempt)
    if (attempt > 0) {
      await new Promise(resolve => setTimeout(resolve, delay));
    }

    try {
      const testRunsResponse =
        await testRunsClient.getTestRunsByTestConfiguration(
          testConfigurationId,
          { limit: 1, sort_by: 'created_at', sort_order: 'desc' }
        );

      if (testRunsResponse.data && testRunsResponse.data.length > 0) {
        return testRunsResponse.data[0];
      }
    } catch (error) {
      // Log warning but continue retrying (except on last attempt)
      if (attempt === maxAttempts - 1) {
        console.warn(
          `Failed to fetch test run after ${maxAttempts} attempts:`,
          error
        );
      }
      // Continue to next attempt
    }
  }

  // Test run not found after all attempts
  return null;
}

const asTagList = (value: unknown): string[] =>
  Array.isArray(value)
    ? value.filter((tag): tag is string => typeof tag === 'string')
    : [];

const asObject = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;

/**
 * The tags a run filtered its tests by; empty when it ran every test. Reads the run's
 * own snapshot first: a schedule's configuration may have changed since the run.
 */
export function runTestsTagged(testRun: TestRunDetail): string[] {
  const snapshot = asObject(testRun.attributes?.run_config);
  if (snapshot) return asTagList(snapshot.tests_tagged);
  return asTagList(
    asObject(testRun.test_configuration?.attributes)?.tests_tagged
  );
}

/** Whether a run's tests carried any or all of its tags. Older snapshots lack it. */
export function runTestsTaggedMatch(
  testRun: TestRunDetail
): string | undefined {
  const match =
    asObject(testRun.attributes?.run_config)?.tests_tagged_match ??
    asObject(testRun.test_configuration?.attributes)?.tests_tagged_match;
  return typeof match === 'string' ? match : undefined;
}

/** How many tests a run plays. Its `total_tests` counts every trial. */
export function plannedTests(
  attributes: TestRunDetail['attributes'] | null
): number {
  return Number(attributes?.tests ?? attributes?.total_tests) || 0;
}
