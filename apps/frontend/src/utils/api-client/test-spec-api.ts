/**
 * Reading and saving a test's shape (turns, expect, simulation, metrics). The one place the
 * UI meets the API's test fields, so the editor and result view never read legacy fields.
 */

import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { isMultiTurnConfig } from '@/utils/api-client/interfaces/multi-turn-test-config';
import { readExpectedToolCalls } from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import { cleanSpec } from '@/utils/test-spec';

type SpecSource = Pick<
  TestDetail,
  | 'turns'
  | 'simulation'
  | 'expect'
  | 'metrics'
  | 'prompt'
  | 'test_configuration'
  | 'test_metadata'
>;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

// TODO(unified-tests): delete once the tests API returns `turns`; it reads the old fields.
function legacySpec(test: SpecSource): TestSpec {
  const config = test.test_configuration;
  const toolCalls = readExpectedToolCalls(config);
  if (isMultiTurnConfig(config)) {
    const contract = test.test_metadata?.evaluation_contract;
    return {
      turns: [],
      simulation: {
        instructions: config.instructions ?? null,
        scenario: config.scenario ?? null,
        min_turns: config.min_turns ?? null,
        max_turns: config.max_turns,
      },
      expect: {
        goal: config.goal,
        restrictions: config.restrictions ?? null,
        tool_calls: toolCalls,
        contract: isRecord(contract) ? contract : null,
      },
      metrics: [],
    };
  }
  return {
    turns: [
      {
        input: test.prompt?.content ?? '',
        files: [],
        expect: {
          response: test.prompt?.expected_response ?? null,
          tool_calls: toolCalls,
        },
      },
    ],
    simulation: null,
    expect: {},
    metrics: [],
  };
}

/** The test's shape as the API returns it. */
export function specOfTest(test: SpecSource): TestSpec {
  if (!Array.isArray(test.turns)) return legacySpec(test);
  return {
    turns: test.turns,
    simulation: test.simulation ?? null,
    expect: test.expect ?? {},
    metrics: test.metrics ?? [],
  };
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
