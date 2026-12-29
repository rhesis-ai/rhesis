import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { MESSAGE_SOURCE } from '@/utils/api-client/interfaces/test-spec';
import { specOfResult } from '@/utils/api-client/test-spec-api';
import { askOf, hasSimulation, sentMessageCount } from '@/utils/test-spec';
import { lastReply } from '@/utils/test-output';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';

// Its output says it simulated even when the result stored no spec.
function storedSimulation(result: TestResultDetail): boolean {
  const output = result.test_output;
  return (
    !!output?.simulation ||
    !!output?.messages?.some(
      message => message.source === MESSAGE_SOURCE.SIMULATED
    )
  );
}

/** Whether the result's test had a simulation. */
export function resultHasSimulation(result: TestResultDetail): boolean {
  return storedSimulation(result) || hasSimulation(specOfResult(result));
}

/** Written user messages the result's test sent, as it ran. */
export function resultSentMessages(result: TestResultDetail): number {
  return sentMessageCount(specOfResult(result));
}

/** What the result's test asked, labelled as a goal or as what the user said. */
export function resultAsk(result: TestResultDetail): {
  label: string;
  text: string;
} {
  const spec = specOfResult(result);
  const text = askOf(spec);
  const goal = spec.simulation?.goal;
  const isGoal = !!goal && text === goal;
  return { label: isGoal ? SPEC_COPY.GOAL : SPEC_COPY.USER_SAYS, text };
}

/** The goal and restrictions the result was judged on. */
export function resultGoal(result: TestResultDetail): {
  goal?: string | null;
  restrictions?: string | null;
} {
  const simulation = result.test_spec?.simulation;
  return {
    goal: simulation?.goal,
    restrictions: simulation?.restrictions,
  };
}

/** What came back: the last sent reply. */
export function resultAnswer(result: TestResultDetail): string {
  return lastReply(result.test_output) ?? '';
}
