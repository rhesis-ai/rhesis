/**
 * Reading and saving a test's shape (turns, expect, simulation, metrics). The one place the
 * UI meets the API's test fields, so the editor and result view never read legacy fields.
 */

import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { FACET, type TestSpec } from '@/utils/api-client/interfaces/test-spec';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type {
  TestDetail,
  TestFacets,
} from '@/utils/api-client/interfaces/tests';
import { cleanSpec } from '@/utils/test-spec';

/** The test's shape as the API returns it. */
export function specOfTest(
  test: Pick<TestDetail, 'turns' | 'simulation' | 'expect' | 'metrics'>
): TestSpec {
  return {
    turns: test.turns ?? [],
    simulation: test.simulation ?? null,
    expect: test.expect ?? {},
    metrics: test.metrics ?? [],
  };
}

/** The test as the result ran it, or its test as it stands when the result kept none. */
export function specOfResult(
  result: Pick<TestResultDetail, 'test_spec' | 'test'>
): TestSpec {
  return result.test_spec ?? specOfTest(result.test ?? {});
}

/** Whether any test in scope simulates; undefined until the facets load. */
export function anySimulates(facets?: TestFacets): boolean | undefined {
  if (!facets) return undefined;
  if (facets.facets) return facets.facets.includes(FACET.SIMULATED);
  // TODO(unified-tests): delete once the facets endpoint reports `facets`.
  return facets.test_types.some(type => type.toLowerCase() === 'multi-turn');
}

/** Save the test's whole shape; the API validates it with the SDK's rules. */
export async function saveTestSpec(
  testId: string,
  spec: TestSpec
): Promise<void> {
  await new ApiClientFactory()
    .getTestsClient()
    .updateTest(testId, cleanSpec(spec));
}
