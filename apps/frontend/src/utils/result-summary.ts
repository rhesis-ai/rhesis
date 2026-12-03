import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import type { Facet } from '@/utils/api-client/interfaces/test-spec';
import { specOfResult } from '@/utils/api-client/test-spec-api';
import { askOf, facetOf, isSingleExchange } from '@/utils/test-spec';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

/** How the result's test ran. */
export function resultFacet(result: TestResultDetail): Facet {
  return facetOf(specOfResult(result));
}

/** Whether the result is a conversation, not one question and its reply. */
export function isConversationResult(result: TestResultDetail): boolean {
  return !isSingleExchange(specOfResult(result));
}

/** What the result's test asked, labelled as a goal or as what the user said. */
export function resultAsk(result: TestResultDetail): {
  label: string;
  text: string;
} {
  const spec = specOfResult(result);
  const text = askOf(spec);
  const isGoal = !!spec.expect.goal && text === spec.expect.goal;
  return { label: isGoal ? SPEC_COPY.GOAL : SPEC_COPY.USER_SAYS, text };
}

/** The reply the last written turn expected, as the test ran. */
export function resultExpectedResponse(
  result: TestResultDetail
): string | undefined {
  const written = specOfResult(result).turns.filter(turn => turn.reply == null);
  return written.at(-1)?.expect?.response ?? undefined;
}

/** What came back: the goal's verdict for a conversation, else the reply. */
export function resultAnswer(result: TestResultDetail): string {
  return isConversationResult(result)
    ? (result.test_output?.goal_evaluation?.reason ?? '')
    : (result.test_output?.output ?? '');
}
