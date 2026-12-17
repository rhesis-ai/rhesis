/** Reading a result's stored `test_output`: its turns, as the conversation views show them. */

import type { FileResponse } from '@/utils/api-client/interfaces/file';
import type {
  ConversationTurn,
  OutputTurn,
  TestOutput,
  TestResultDetail,
} from '@/utils/api-client/interfaces/test-results';
import {
  TURN_SOURCE,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { isGiven } from '@/utils/test-spec';

/** An output turn as the conversation views show it, numbered from 1. */
export function conversationTurnOf(turn: OutputTurn): ConversationTurn {
  return { ...turn, turn: turn.index + 1 };
}

/**
 * Each written turn's expectations next to what happened, matched by place. Turns past
 * the written ones were simulated and expected nothing of their own.
 */
export function withExpectations(
  conversation: ConversationTurn[],
  spec: Pick<TestSpec, 'turns'>
): ConversationTurn[] {
  return conversation.map((turn, i) => {
    const written = spec.turns[i];
    if (!written) return turn;
    return { ...turn, expected: isGiven(written) ? null : written.expect };
  });
}

export function mergeSpanFilesIntoConversation(
  conversation: ConversationTurn[],
  spanFiles: FileResponse[][]
): ConversationTurn[] {
  if (spanFiles.length === 0) return conversation;
  return conversation.map((turn, i) => ({
    ...turn,
    span_files: spanFiles[i] ?? [],
  }));
}

/**
 * A result's turns as it stored them, with each turn's span files (one list per turn root,
 * in order) and what each written turn expected.
 */
export function turnsOfResult(
  result: Pick<TestResultDetail, 'test_output' | 'test_spec'>,
  spanFiles: FileResponse[][] = []
): ConversationTurn[] {
  const turns = (result.test_output?.turns ?? []).map(conversationTurnOf);
  return withExpectations(
    mergeSpanFilesIntoConversation(turns, spanFiles),
    result.test_spec ?? { turns: [] }
  );
}

/** Whether the turn was sent to the endpoint: given history never is. */
export function isSentTurn(turn: Pick<ConversationTurn, 'source'>): boolean {
  return turn.source !== TURN_SOURCE.GIVEN;
}

/** The turns sent to the endpoint, by number: every turn but given history. */
export function sentTurnNumbers(
  turns: Pick<ConversationTurn, 'turn' | 'source'>[]
): number[] {
  return turns.filter(isSentTurn).map(t => t.turn);
}

/** How many turns of a run were sent, so a check citing all of them names none. */
export function sentTurnCount(output: TestOutput | null | undefined): number {
  return (output?.turns ?? []).filter(isSentTurn).length;
}

/** One question and its reply, sent, with nothing simulated: shown as an exchange. */
export function isSingleReply(output: TestOutput | null | undefined): boolean {
  const turns = output?.turns ?? [];
  return turns.length === 1 && turns[0].source === TURN_SOURCE.SCRIPT;
}

/** The last sent turn's reply. */
export function lastReply(
  output: TestOutput | null | undefined
): string | undefined {
  return (
    (output?.turns ?? []).filter(turn => isSentTurn(turn) && turn.reply).at(-1)
      ?.reply ?? undefined
  );
}
