import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { FACET, type Facet } from '@/utils/api-client/interfaces/test-spec';
import { specOfResult } from '@/utils/api-client/test-spec-api';
import { askOf, facetOf, isSingleExchange } from '@/utils/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

// TODO(unified-tests): old results mark a simulation only by what they stored.
function storedSimulation(result: TestResultDetail): boolean {
  if (result.test_spec) return false;
  const output = result.test_output;
  return !!(
    output?.conversation_summary?.length ||
    output?.goal_evaluation ||
    output?.turns_used
  );
}

/** How the result's test ran. */
export function resultFacet(result: TestResultDetail): Facet {
  return storedSimulation(result)
    ? FACET.SIMULATED
    : facetOf(specOfResult(result));
}

/** Whether the result is a conversation, not one question and its reply. */
export function isConversationResult(result: TestResultDetail): boolean {
  return storedSimulation(result) || !isSingleExchange(specOfResult(result));
}

/** What the result's test asked, labelled as a goal or as what the user said. */
export function resultAsk(
  result: TestResultDetail,
  prompts: Record<string, { content: string }> = {}
): { label: string; text: string } {
  const spec = specOfResult(result);
  const text =
    // TODO(unified-tests): old results read the prompt as it ran from the run's map.
    (!result.test_spec && result.prompt_id
      ? prompts[result.prompt_id]?.content
      : '') || askOf(spec);
  const isGoal = !!spec.expect.goal && text === spec.expect.goal;
  return { label: isGoal ? SPEC_COPY.GOAL : SPEC_COPY.USER_SAYS, text };
}

/** The reply the last written turn expected, as the test ran. */
export function resultExpectedResponse(
  result: TestResultDetail,
  prompts: Record<string, { expected_response?: string }> = {}
): string | undefined {
  if (result.test_spec) {
    const written = result.test_spec.turns.filter(turn => turn.reply == null);
    return written.at(-1)?.expect?.response ?? undefined;
  }
  // TODO(unified-tests): old results read the prompt as it ran from the run's map.
  return (
    (result.prompt_id && prompts[result.prompt_id]?.expected_response) ||
    result.test?.prompt?.expected_response
  );
}

/** What came back: the goal's verdict for a conversation, else the reply. */
export function resultAnswer(result: TestResultDetail): string {
  return isConversationResult(result)
    ? (result.test_output?.goal_evaluation?.reason ?? '')
    : (result.test_output?.output ?? '');
}
