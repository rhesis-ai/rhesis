import {
  DEFAULT_MAX_MESSAGES,
  TURN_ATTRIBUTE,
  type Message,
  type ReplyExpect,
  type Simulation,
  type TestMetric,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import {
  type DraftList,
  draftIsValid,
  draftList,
  draftSignature,
  listCalls,
} from '@/components/tests/spec-editor/expected-tool-calls-draft';
import {
  assistantMessage,
  historyPlaces,
  isUser,
  pinnedPlace,
  userMessage,
} from '@/utils/test-spec';

/**
 * One message as the editor holds it. A user message carries what its reply should be,
 * so the expectation moves with the message when messages are added or removed.
 */
export interface MessageDraft {
  key: string;
  message: Message;
  response: string;
  calls: DraftList;
  /** Expected context, one text each; empty ones aren't saved. */
  context: string[];
}

/** The editor's copy of everything the Test configuration card saves. */
export interface ConfigDraft {
  messages: MessageDraft[];
  /** Kept after "Remove simulation" until save, so setting it up again restores it. */
  simulation: Simulation;
  simulate: boolean;
  /** The conversation's tool calls. */
  calls: DraftList;
  metrics: TestMetric[];
  /** Project metrics attached to the test. */
  attachedIds: string[];
  /** Test parameters as JSON text. */
  parameters: string;
}

let lastKey = 0;
function nextKey(): string {
  lastKey += 1;
  return `message-${lastKey}`;
}

export function messageDraft(
  message: Message,
  reply: ReplyExpect = {}
): MessageDraft {
  return {
    key: nextKey(),
    message,
    response: reply.response ?? '',
    calls: draftList(reply.tool_calls ?? null),
    context: reply.context ?? [],
  };
}

export function parametersText(
  parameters: Record<string, unknown> | null | undefined
): string {
  return parameters && Object.keys(parameters).length
    ? JSON.stringify(parameters, null, 2)
    : '';
}

export function configDraft(
  spec: TestSpec,
  attachedIds: string[],
  parameters: Record<string, unknown> | null | undefined
): ConfigDraft {
  let place = -1;
  return {
    messages: spec.messages.map(message => {
      if (!isUser(message)) return messageDraft(message);
      place += 1;
      return messageDraft(message, spec.expect.replies?.[place]);
    }),
    simulation: spec.simulation ?? { max_messages: DEFAULT_MAX_MESSAGES },
    simulate: !!spec.simulation,
    calls: draftList(spec.expect.tool_calls ?? null),
    metrics: spec.metrics,
    attachedIds,
    parameters: parametersText(parameters),
  };
}

/** The user message drafts, in place order. */
export function userDrafts(
  draft: Pick<ConfigDraft, 'messages'>
): MessageDraft[] {
  return draft.messages.filter(m => isUser(m.message));
}

/** The user messages the test sends, with their places: history has a reply already. */
export function sentDrafts(
  draft: Pick<ConfigDraft, 'messages'>
): { item: MessageDraft; place: number }[] {
  const given = new Set(
    historyPlaces({ messages: draft.messages.map(m => m.message) })
  );
  return userDrafts(draft)
    .map((item, place) => ({ item, place }))
    .filter(({ place }) => !given.has(place));
}

export function specOfDraft(draft: ConfigDraft): TestSpec {
  const sent = new Set(sentDrafts(draft).map(({ item }) => item));
  const replies: ReplyExpect[] = userDrafts(draft).map(m => {
    const reply: ReplyExpect = {};
    // Nothing is expected of history; the draft keeps what was typed in case it is sent again.
    if (!sent.has(m)) return reply;
    if (m.response.trim()) reply.response = m.response;
    const calls = listCalls(m.calls);
    if (calls) reply.tool_calls = calls;
    const context = m.context.filter(text => text.trim());
    if (context.length) reply.context = context;
    return reply;
  });
  return {
    messages: draft.messages.map(m => m.message),
    simulation: draft.simulate ? draft.simulation : null,
    expect: { tool_calls: listCalls(draft.calls), replies },
    metrics: draft.metrics,
  };
}

/** Parsed parameters, null for none, or undefined when the text isn't a JSON object. */
export function parsedParameters(
  text: string
): Record<string, unknown> | null | undefined {
  if (!text.trim()) return null;
  try {
    const value: unknown = JSON.parse(text);
    if (typeof value !== 'object' || value === null || Array.isArray(value)) {
      return undefined;
    }
    const record = value as Record<string, unknown>;
    return Object.keys(record).length ? record : null;
  } catch {
    return undefined;
  }
}

/** Every tool-call list the draft saves parses. History replies save none. */
export function callsAreValid(draft: ConfigDraft): boolean {
  const replyLists = sentDrafts(draft).map(({ item }) => item.calls);
  return draftIsValid([draft.calls, ...replyLists]);
}

/** What the draft saves, compared to tell whether it changed. Unparsed calls count as typed. */
export function draftKey(draft: ConfigDraft): string {
  const lists = [draft.calls, ...userDrafts(draft).map(m => m.calls)];
  const none = draftList(null);
  return JSON.stringify({
    spec: specOfDraft({
      ...draft,
      calls: none,
      messages: draft.messages.map(m => ({ ...m, calls: none })),
    }),
    calls: draftSignature(lists),
    attached: [...draft.attachedIds].sort(),
    parameters: draft.parameters.trim(),
  });
}

/** `metrics` with every pin to a reply moved: `moves[old] = new`, null when removed. */
function repinMetrics(
  metrics: TestMetric[],
  moves: (number | null)[]
): TestMetric[] {
  return metrics.flatMap(metric => {
    const place = pinnedPlace(metric);
    if (place === null || !metric.target) return [metric];
    const next = moves[place];
    if (next === null || next === undefined) return [];
    if (next === place) return [metric];
    return [
      {
        ...metric,
        target: {
          ...metric.target,
          where: (metric.target.where ?? []).map(c =>
            c.field === TURN_ATTRIBUTE.INDEX && c.value === place
              ? { ...c, value: next }
              : c
          ),
        },
      },
    ];
  });
}

/**
 * The draft without the turn whose user message is at `index`: its history reply and the
 * metrics pinned to it go too.
 */
export function removeTurn(draft: ConfigDraft, index: number): ConfigDraft {
  const next = draft.messages[index + 1];
  const removeReply = !!next && !isUser(next.message);
  const place = draft.messages
    .slice(0, index)
    .filter(m => isUser(m.message)).length;
  const count = userDrafts(draft).length;
  const moves = Array.from({ length: count }, (_, old) =>
    old === place ? null : old > place ? old - 1 : old
  );
  return {
    ...draft,
    messages: draft.messages.filter(
      (_, i) => i !== index && !(removeReply && i === index + 1)
    ),
    metrics: repinMetrics(draft.metrics, moves),
  };
}

export function addTurn(draft: ConfigDraft): ConfigDraft {
  return {
    ...draft,
    messages: [...draft.messages, messageDraft(userMessage())],
  };
}

/**
 * Turns the turn whose user message is at `index` into history, or back into one that is
 * sent. Its text moves along: the expected response becomes the history's reply, and back.
 */
export function toggleHistory(draft: ConfigDraft, index: number): ConfigDraft {
  const messages = [...draft.messages];
  const turn = messages[index];
  const reply = messages[index + 1];
  if (reply && !isUser(reply.message)) {
    messages.splice(index, 2, { ...turn, response: reply.message.content });
  } else {
    messages.splice(
      index,
      1,
      { ...turn, response: '' },
      messageDraft(assistantMessage(turn.response))
    );
  }
  return { ...draft, messages };
}

export function setMessage(
  draft: ConfigDraft,
  key: string,
  changes: Partial<Omit<MessageDraft, 'key'>>
): ConfigDraft {
  return {
    ...draft,
    messages: draft.messages.map(m =>
      m.key === key ? { ...m, ...changes } : m
    ),
  };
}
