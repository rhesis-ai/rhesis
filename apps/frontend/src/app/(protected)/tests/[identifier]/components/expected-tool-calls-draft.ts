import type {
  ExpectedToolCall,
  ExpectedToolCallsPerTurn,
} from '@/utils/api-client/interfaces/expected-tool-calls';

/** One call as the editor holds it: arguments stay text until they parse. */
export interface DraftCall {
  /** Stable React key; calls can be reordered. */
  key: string;
  name: string;
  anyArguments: boolean;
  argumentsText: string;
}

/** One list of calls; `expected: false` is "no expectation" (stored as null). */
export interface DraftList {
  key: string;
  expected: boolean;
  calls: DraftCall[];
}

/**
 * A single-turn test has one list; a multi-turn test one per turn, and may also carry a
 * list for the whole conversation, which the card can only keep or remove.
 */
export interface ExpectedCallsDraft {
  lists: DraftList[];
  wholeConversation: ExpectedToolCall[] | null;
}

export interface CallErrors {
  name?: string;
  arguments?: string;
}

export const EMPTY_ARGUMENTS = '{}';
export const NAME_REQUIRED = "Enter the tool's name.";
export const ARGUMENTS_NOT_AN_OBJECT =
  'Arguments must be a JSON object, like {"order_id": "ORD-1"}.';

let lastKey = 0;
function nextKey(): string {
  lastKey += 1;
  return `call-${lastKey}`;
}

export function draftCall(call?: ExpectedToolCall): DraftCall {
  return {
    key: nextKey(),
    name: call?.name ?? '',
    anyArguments: !call?.arguments,
    argumentsText: call?.arguments
      ? JSON.stringify(call.arguments, null, 2)
      : EMPTY_ARGUMENTS,
  };
}

export function draftList(calls: ExpectedToolCall[] | null): DraftList {
  return {
    key: nextKey(),
    expected: calls !== null,
    calls: (calls ?? []).map(draftCall),
  };
}

export function singleTurnDraft(
  calls: ExpectedToolCall[] | null
): ExpectedCallsDraft {
  return { lists: [draftList(calls)], wholeConversation: null };
}

export function multiTurnDraft(
  perTurn: ExpectedToolCallsPerTurn | null,
  wholeConversation: ExpectedToolCall[] | null = null
): ExpectedCallsDraft {
  return { lists: (perTurn ?? []).map(draftList), wholeConversation };
}

function parsedArguments(text: string): Record<string, unknown> | undefined {
  try {
    const value: unknown = JSON.parse(text);
    return typeof value === 'object' && value !== null && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : undefined;
  } catch {
    return undefined;
  }
}

export function callErrors(call: DraftCall): CallErrors {
  const errors: CallErrors = {};
  if (!call.name.trim()) errors.name = NAME_REQUIRED;
  if (!call.anyArguments && parsedArguments(call.argumentsText) === undefined) {
    errors.arguments = ARGUMENTS_NOT_AN_OBJECT;
  }
  return errors;
}

/** Only lists with an expectation are saved, so only those are checked. */
export function draftIsValid(draft: ExpectedCallsDraft): boolean {
  return draft.lists.every(
    list =>
      !list.expected ||
      list.calls.every(call => Object.keys(callErrors(call)).length === 0)
  );
}

function toCall(call: DraftCall): ExpectedToolCall {
  const parsed = call.anyArguments
    ? undefined
    : parsedArguments(call.argumentsText);
  return parsed
    ? { name: call.name.trim(), arguments: parsed }
    : { name: call.name.trim() };
}

export function listCalls(list: DraftList): ExpectedToolCall[] | null {
  return list.expected ? list.calls.map(toCall) : null;
}

/** What the draft saves, compared to tell whether it changed. Unparsed text counts as is. */
export function draftSignature(draft: ExpectedCallsDraft): string {
  return JSON.stringify({
    lists: draft.lists.map(list =>
      list.expected
        ? list.calls.map(call => ({
            name: call.name,
            arguments: call.anyArguments ? null : call.argumentsText,
          }))
        : null
    ),
    whole: draft.wholeConversation !== null,
  });
}

/** `items` with the item at `from` moved to `to`. */
export function moved<T>(items: T[], from: number, to: number): T[] {
  if (to < 0 || to >= items.length) return items;
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}
