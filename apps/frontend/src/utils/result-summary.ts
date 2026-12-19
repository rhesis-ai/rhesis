import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  FACET,
  TURN_SOURCE,
  type Facet,
} from '@/utils/api-client/interfaces/test-spec';
import { specOfResult } from '@/utils/api-client/test-spec-api';
import {
  askOf,
  facetOf,
  isSingleExchange,
  writtenTurnCount,
} from '@/utils/test-spec';
import { isSingleReply, lastReply } from '@/utils/test-output';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { FACET_LABELS, turnCountLabel } from '@/constants/test-facets';

// Its output says it simulated even when the result stored no spec.
function storedSimulation(result: TestResultDetail): boolean {
  const output = result.test_output;
  return (
    !!output?.simulation ||
    !!output?.turns?.some(turn => turn.source === TURN_SOURCE.SIMULATED)
  );
}

/** How the result's test ran. */
export function resultFacet(result: TestResultDetail): Facet {
  return storedSimulation(result)
    ? FACET.SIMULATED
    : facetOf(specOfResult(result));
}

/** Written turns the result's test sent, as it ran. */
export function resultSentTurns(result: TestResultDetail): number {
  return writtenTurnCount(specOfResult(result));
}

/** How the result's test ran, in short: "Simulated", or how many turns it sent. */
export function resultRunsAs(result: TestResultDetail): string {
  const facet = resultFacet(result);
  return facet === FACET.SIMULATED
    ? FACET_LABELS[facet]
    : turnCountLabel(resultSentTurns(result));
}

/** Whether the result is a conversation, not one question and its reply. */
export function isConversationResult(result: TestResultDetail): boolean {
  // A run that sent nothing is read from its test.
  return result.test_output?.turns?.length
    ? !isSingleReply(result.test_output)
    : !isSingleExchange(specOfResult(result));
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

/** The goal and restrictions the result was judged on. */
export function resultGoal(result: TestResultDetail): {
  goal?: string | null;
  restrictions?: string | null;
} {
  return result.test_spec?.expect ?? {};
}

/** The reply the last written turn expected, as the test ran. */
export function resultExpectedResponse(
  result: TestResultDetail
): string | undefined {
  const written = (result.test_spec?.turns ?? []).filter(
    turn => turn.reply == null
  );
  return written.at(-1)?.expect?.response ?? undefined;
}

/** What came back: the last sent turn's reply. */
export function resultAnswer(result: TestResultDetail): string {
  return lastReply(result.test_output) ?? '';
}
