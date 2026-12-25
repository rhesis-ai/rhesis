import type { ConversationMessage } from '@/utils/api-client/interfaces/tests';
import {
  DEFAULT_MAX_MESSAGES,
  type Message,
  type ReplyExpect,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { assistantMessage, cleanSpec, userMessage } from '@/utils/test-spec';

/** How the chosen messages are kept in the new test. */
export const KEEP_AS = {
  /** Every user message sent again; the last reply becomes the expected response. */
  WRITTEN: 'written',
  /** Every exchange but the last written in as history; the last message is sent and checked. */
  GIVEN: 'given',
} as const;
export type KeepAs = (typeof KEEP_AS)[keyof typeof KEEP_AS];

export const USER = 'user';
export const ASSISTANT = 'assistant';

/** One user message with the assistant reply that follows it. */
export interface ChatExchange {
  input: string;
  reply: string | null;
}

/** The conversation's exchanges: each user message with the assistant reply that follows it. */
export function exchangesOfChat(
  messages: ConversationMessage[]
): ChatExchange[] {
  const exchanges: ChatExchange[] = [];
  for (const message of messages) {
    if (message.role === USER) {
      exchanges.push({ input: message.content, reply: null });
    } else if (message.role === ASSISTANT && exchanges.length) {
      const last = exchanges[exchanges.length - 1];
      last.reply =
        last.reply === null
          ? message.content
          : `${last.reply}\n${message.content}`;
    }
  }
  return exchanges;
}

export interface SpecChoices {
  keepAs: KeepAs;
  goal: string;
  simulate: boolean;
}

/** The test the chosen exchanges make. */
export function specFromConversation(
  exchanges: ChatExchange[],
  { keepAs, goal, simulate }: SpecChoices
): TestSpec {
  const last = exchanges.length - 1;
  const messages: Message[] = [];
  const replies: ReplyExpect[] = [];
  exchanges.forEach((exchange, i) => {
    messages.push(userMessage(exchange.input));
    if (keepAs === KEEP_AS.GIVEN && i < last) {
      messages.push(assistantMessage(exchange.reply ?? ''));
      replies.push({});
      return;
    }
    // Only the last reply is a reference; earlier ones vary from run to run.
    const response = i === last && !simulate ? exchange.reply : null;
    replies.push({ response });
  });
  return cleanSpec({
    messages,
    simulation: simulate ? { goal, max_messages: DEFAULT_MAX_MESSAGES } : null,
    expect: { replies },
    metrics: [],
  });
}
