import type {
  ConversationTurn,
  OutputMessage,
} from '@/utils/api-client/interfaces/test-results';
import type {
  Message,
  ReplyExpect,
  TestSpec,
} from '@/utils/api-client/interfaces/test-spec';

/** One exchange as tests write it: what the user said and what came back. */
export type ExchangeFixture = Omit<
  ConversationTurn,
  'turn' | 'expected' | 'span_files'
>;

/** A test's output messages, two per exchange; no reply message when nothing came back. */
export function outputMessages(exchanges: ExchangeFixture[]): OutputMessage[] {
  return exchanges.flatMap(
    ({
      index,
      source = 'script',
      input,
      files,
      reasoning,
      span_id,
      ...reply
    }) => {
      const said: OutputMessage = {
        role: 'user',
        place: index,
        source,
        content: input,
        files,
        reasoning,
        span_id,
      };
      if (reply.reply === undefined && !reply.error) return [said];
      return [
        said,
        {
          role: 'assistant',
          place: index,
          source,
          content: reply.reply ?? null,
          span_id,
          context: reply.context,
          metadata: reply.metadata,
          tool_calls: reply.tool_calls,
          fields: reply.fields,
          error: reply.error,
        },
      ];
    }
  );
}

/** A written step: the user's message, the reply when it is history, and what's expected. */
export interface StepFixture {
  input: string;
  reply?: string;
  expect?: ReplyExpect;
}

/** A spec's messages and reply expectations from written steps. */
export function writtenSpec(
  steps: StepFixture[]
): Pick<TestSpec, 'messages' | 'expect'> {
  const messages: Message[] = steps.flatMap(step => [
    { role: 'user' as const, content: step.input },
    ...(step.reply === undefined
      ? []
      : [{ role: 'assistant' as const, content: step.reply }]),
  ]);
  const replies = steps.map(step => step.expect ?? {});
  return {
    messages,
    expect: replies.some(r => Object.keys(r).length) ? { replies } : {},
  };
}
