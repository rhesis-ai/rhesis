/**
 * Reading and saving a test's shape (messages, expect, simulation, metrics). The one place
 * the UI meets the API's test fields, so the editor and result view never read legacy fields.
 */

import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type {
  TestDetail,
  TestFacets,
  TestUpdate,
} from '@/utils/api-client/interfaces/tests';
import { cleanSpec } from '@/utils/test-spec';

/** The test's shape as the API returns it. */
export function specOfTest(
  test: Pick<TestDetail, 'messages' | 'simulation' | 'expect' | 'metrics'>
): TestSpec {
  return {
    messages: test.messages ?? [],
    simulation: test.simulation ?? null,
    expect: test.expect ?? {},
    metrics: test.metrics ?? [],
  };
}

/** The test as the result ran it; empty when the result stored none. */
export function specOfResult(
  result: Pick<TestResultDetail, 'test_spec'>
): TestSpec {
  return result.test_spec ?? specOfTest({});
}

/** Whether any test in scope has a simulation; undefined until the facets load. */
export function anySimulates(facets?: TestFacets): boolean | undefined {
  if (!facets) return undefined;
  if (facets.has_simulation) return facets.has_simulation.includes(true);
  return facets.facets?.includes('simulated') ?? false;
}

/** Save the test's whole shape, plus any other fields; the API validates it with the SDK's rules. */
export async function saveTestSpec(
  testId: string,
  spec: TestSpec,
  extra: Omit<TestUpdate, keyof TestSpec> = {}
): Promise<void> {
  await new ApiClientFactory()
    .getTestsClient()
    .updateTest(testId, { ...cleanSpec(spec), ...extra });
}
