/** Reading a result's stored `test_output`: its messages, paired into exchanges by place. */

import type { FileResponse } from '@/utils/api-client/interfaces/file';
import type {
  ConversationTurn,
  OutputMessage,
  TestOutput,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import {
  MESSAGE_ROLE,
  MESSAGE_SOURCE,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { historyPlaces } from '@/utils/test-spec';

/** A run's messages as exchanges: each user message with its reply, numbered from 1. */
export function exchangesOf(messages: OutputMessage[]): ConversationTurn[] {
  const byPlace = new Map<number, ConversationTurn>();
  for (const message of messages) {
    const exchange: ConversationTurn = byPlace.get(message.place) ?? {
      index: message.place,
      turn: message.place + 1,
      source: message.source,
      input: '',
    };
    if (message.role === MESSAGE_ROLE.USER) {
      exchange.input = message.content ?? '';
      exchange.files = message.files;
      exchange.reasoning = message.reasoning;
    } else {
      exchange.reply = message.content;
      exchange.tool_calls = message.tool_calls;
      exchange.context = message.context;
      exchange.metadata = message.metadata;
      exchange.fields = message.fields;
      exchange.error = message.error;
    }
    exchange.span_id = exchange.span_id ?? message.span_id;
    byPlace.set(message.place, exchange);
  }
  return [...byPlace.values()].sort((a, b) => a.index - b.index);
}

/**
 * Each written reply's expectations next to what happened, matched by place. A history
 * message's reply is written, and replies past the written messages were simulated, so
 * neither expects anything.
 */
export function withExpectations(
  conversation: ConversationTurn[],
  spec: Pick<TestSpec, 'messages' | 'expect'>
): ConversationTurn[] {
  const given = new Set(historyPlaces(spec));
  return conversation.map(exchange => {
    const reply = spec.expect.replies?.[exchange.index];
    if (given.has(exchange.index)) return { ...exchange, expected: null };
    return reply ? { ...exchange, expected: reply } : exchange;
  });
}

export function mergeSpanFilesIntoConversation(
  conversation: ConversationTurn[],
  spanFiles: FileResponse[][]
): ConversationTurn[] {
  if (spanFiles.length === 0) return conversation;
  return conversation.map((exchange, i) => ({
    ...exchange,
    span_files: spanFiles[i] ?? [],
  }));
}

/**
 * A result's exchanges as it stored them, with each one's span files (one list per
 * exchange root, in order) and what each written reply expected.
 */
export function turnsOfResult(
  result: Pick<TestResultDetail, 'test_output' | 'test_spec'>,
  spanFiles: FileResponse[][] = []
): ConversationTurn[] {
  const exchanges = exchangesOf(result.test_output?.messages ?? []);
  return withExpectations(
    mergeSpanFilesIntoConversation(exchanges, spanFiles),
    result.test_spec ?? { messages: [], expect: {} }
  );
}

/** Whether the exchange was sent to the endpoint: written history never is. */
export function isSentTurn(turn: Pick<ConversationTurn, 'source'>): boolean {
  return turn.source !== MESSAGE_SOURCE.GIVEN;
}

/** The exchanges sent to the endpoint, by number: every one but written history. */
export function sentTurnNumbers(
  turns: Pick<ConversationTurn, 'turn' | 'source'>[]
): number[] {
  return turns.filter(isSentTurn).map(t => t.turn);
}

function sentReplies(output: TestOutput | null | undefined): OutputMessage[] {
  return (output?.messages ?? []).filter(
    m => m.role === MESSAGE_ROLE.ASSISTANT && m.source !== MESSAGE_SOURCE.GIVEN
  );
}

/** How many user messages of a run were sent, so a check citing all of them names none. */
export function sentMessageCount(
  output: TestOutput | null | undefined
): number {
  return (output?.messages ?? []).filter(
    m => m.role === MESSAGE_ROLE.USER && m.source !== MESSAGE_SOURCE.GIVEN
  ).length;
}

/** The endpoint's last reply. */
export function lastReply(
  output: TestOutput | null | undefined
): string | undefined {
  return (
    sentReplies(output)
      .filter(m => m.content)
      .at(-1)?.content ?? undefined
  );
}
