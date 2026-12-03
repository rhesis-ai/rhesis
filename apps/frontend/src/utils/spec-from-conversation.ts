import type { ConversationMessage } from '@/utils/api-client/interfaces/tests';
import type { TestSpec, Turn } from '@/utils/api-client/interfaces/test-spec';
import { DEFAULT_MAX_TURNS } from '@/utils/api-client/interfaces/test-spec';
import { cleanSpec } from '@/utils/test-spec';

/** How the chosen turns are kept in the new test. */
export const KEEP_AS = {
  /** Every turn written and sent again; the last reply becomes the expected response. */
  WRITTEN: 'written',
  /** Every turn but the last handed over as history; the last is sent and checked. */
  GIVEN: 'given',
} as const;
export type KeepAs = (typeof KEEP_AS)[keyof typeof KEEP_AS];

const USER = 'user';
const ASSISTANT = 'assistant';

export interface ConversationTurn {
  input: string;
  reply: string | null;
}

/** The conversation's turns: each user message with the assistant reply that follows it. */
export function turnsOf(messages: ConversationMessage[]): ConversationTurn[] {
  const turns: ConversationTurn[] = [];
  for (const message of messages) {
    if (message.role === USER) {
      turns.push({ input: message.content, reply: null });
    } else if (message.role === ASSISTANT && turns.length) {
      const last = turns[turns.length - 1];
      last.reply =
        last.reply === null
          ? message.content
          : `${last.reply}\n${message.content}`;
    }
  }
  return turns;
}

export interface SpecChoices {
  keepAs: KeepAs;
  goal: string;
  simulate: boolean;
}

/** The test the chosen turns make. */
export function specFromConversation(
  turns: ConversationTurn[],
  { keepAs, goal, simulate }: SpecChoices
): TestSpec {
  const last = turns.length - 1;
  const written: Turn[] = turns.map((turn, i) => {
    if (keepAs === KEEP_AS.GIVEN && i < last) {
      return { input: turn.input, reply: turn.reply ?? '', files: [] };
    }
    // Only the last reply is a reference; earlier ones vary from run to run.
    const response = i === last && !simulate ? turn.reply : null;
    return { input: turn.input, files: [], expect: { response } };
  });
  return cleanSpec({
    turns: written,
    simulation: simulate ? { max_turns: DEFAULT_MAX_TURNS } : null,
    expect: { goal },
    metrics: [],
  });
}
