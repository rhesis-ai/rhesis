/**
 * Rules and helpers for a test's shape, mirroring `rhesis.sdk.spec.models`. The backend
 * validates every save with the SDK; these let the editor say what's wrong before it saves.
 */

import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import {
  MAX_GOAL_LENGTH,
  MAX_GUIDANCE_LENGTH,
  MAX_MESSAGES,
  MAX_SCENARIO_LENGTH,
  MESSAGE_ROLE,
  TURN_ATTRIBUTE,
  type Expect,
  type Message,
  type ReplyExpect,
  type Simulation,
  type TestMetric,
  type TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { METRIC_TARGET, CONDITION_OP } from '@/utils/metric-targets';

export function isUser(message: Pick<Message, 'role'>): boolean {
  return message.role === MESSAGE_ROLE.USER;
}

export function hasSimulation(spec: Pick<TestSpec, 'simulation'>): boolean {
  return !!spec.simulation;
}

export function userMessages(spec: Pick<TestSpec, 'messages'>): Message[] {
  return spec.messages.filter(isUser);
}

/** The place of each message: the index of its user message among user messages. */
export function placesOf(messages: Pick<Message, 'role'>[]): number[] {
  let place = -1;
  return messages.map(message => {
    if (isUser(message)) place += 1;
    return Math.max(place, 0);
  });
}

/** Places of the user messages that are history: an assistant message follows them. */
export function historyPlaces(spec: Pick<TestSpec, 'messages'>): number[] {
  const places: number[] = [];
  let place = -1;
  for (const message of spec.messages) {
    if (isUser(message)) place += 1;
    else if (place >= 0) places.push(place);
  }
  return places;
}

/** Places of the user messages sent to the endpoint. */
export function sentPlaces(spec: Pick<TestSpec, 'messages'>): number[] {
  const given = new Set(historyPlaces(spec));
  return userMessages(spec)
    .map((_, place) => place)
    .filter(place => !given.has(place));
}

/** Written user messages the test sends: history doesn't count, nor Penelope's. */
export function sentMessageCount(spec: Pick<TestSpec, 'messages'>): number {
  return sentPlaces(spec).length;
}

/** The expected values for the reply at `place`, empty when none are written. */
export function replyExpect(
  expect: Pick<Expect, 'replies'>,
  place: number
): ReplyExpect {
  return expect.replies?.[place] ?? {};
}

function blank(text: string | null | undefined): boolean {
  return !text || !text.trim();
}

function saysAnything(reply: ReplyExpect | undefined): boolean {
  return (
    !!reply &&
    (!blank(reply.response) ||
      reply.tool_calls != null ||
      !!reply.context?.length)
  );
}

function tooLong(
  field: string,
  text: string | null | undefined,
  max: number
): string[] {
  return (text?.trim().length ?? 0) > max
    ? [`${field}: at most ${max} characters`]
    : [];
}

function simulationProblems(
  simulation: Simulation | null | undefined
): string[] {
  if (!simulation) return [];
  const { min_messages: min, max_messages: max } = simulation;
  const problems = [
    ...tooLong('simulation.goal', simulation.goal, MAX_GOAL_LENGTH),
    ...tooLong(
      'simulation.restrictions',
      simulation.restrictions,
      MAX_GUIDANCE_LENGTH
    ),
    ...tooLong('simulation.scenario', simulation.scenario, MAX_SCENARIO_LENGTH),
    ...tooLong(
      'simulation.instructions',
      simulation.instructions,
      MAX_GUIDANCE_LENGTH
    ),
  ];
  const outOfRange = (n: number | null | undefined) =>
    n != null && (n < 1 || n > MAX_MESSAGES);
  if (outOfRange(min) || outOfRange(max)) {
    problems.push(`simulation: message limits run from 1 to ${MAX_MESSAGES}`);
  } else if (min != null && max != null && min > max) {
    problems.push(
      'simulation.min_messages cannot be above simulation.max_messages'
    );
  }
  return problems;
}

/** Worded as the SDK words it. */
export const LAST_IS_HISTORY =
  "messages: without a simulation the last message is the user's, so something is sent";

function orderProblems(spec: TestSpec): string[] {
  const { messages } = spec;
  const problems: string[] = [];
  if (messages.length && !isUser(messages[0])) {
    problems.push("messages[0]: the first message is the user's");
  }
  for (let index = 1; index < messages.length; index += 1) {
    if (!isUser(messages[index]) && !isUser(messages[index - 1])) {
      problems.push(`messages[${index}]: two assistant messages in a row`);
    }
  }
  const last = messages.at(-1);
  if (!spec.simulation && last && !isUser(last)) {
    problems.push(LAST_IS_HISTORY);
  }
  if (userMessages(spec).length > MAX_MESSAGES) {
    problems.push(`messages: at most ${MAX_MESSAGES} user messages`);
  }
  return problems;
}

function messageProblems(messages: Message[]): string[] {
  const seen = new Map<string, number>();
  const problems: string[] = [];
  messages.forEach((message, index) => {
    const where = `messages[${index}]`;
    if (isUser(message) && blank(message.content)) {
      problems.push(`${where}.content: a user message says something`);
    }
    if (!isUser(message) && message.files?.length) {
      problems.push(`${where}.files: files go on user messages`);
    }
    for (const fileId of message.files ?? []) {
      const first = seen.get(fileId);
      if (first !== undefined) {
        problems.push(
          `${where}.files: file ${fileId} is already on messages[${first}]`
        );
      } else {
        seen.set(fileId, index);
      }
    }
  });
  return problems;
}

function replyProblems(spec: TestSpec): string[] {
  const count = userMessages(spec).length;
  const replies = spec.expect.replies ?? [];
  const problems: string[] = [];
  if (replies.length > count) {
    problems.push(
      `expect.replies: ${replies.length} items for ${count} user messages`
    );
  }
  for (const place of historyPlaces(spec)) {
    if (saysAnything(replies[place])) {
      problems.push(
        `expect.replies[${place}]: user message ${place} is history, its reply is written`
      );
    }
  }
  return problems;
}

function metricProblems(metrics: TestMetric[]): string[] {
  const problems: string[] = [];
  const ids = metrics.map(metric => metric.id);
  const names = metrics.map(metric => metric.name.trim().toLowerCase());
  if (new Set(ids).size !== ids.length) {
    problems.push('metrics: two metrics share an id');
  }
  if (new Set(names).size !== names.length) {
    problems.push('metrics: two metrics share a name');
  }
  return problems;
}

/** What the test asks, as the tests API names it: the first user message, else the goal. */
export function askOf(spec: Pick<TestSpec, 'messages' | 'simulation'>): string {
  const first = spec.messages.find(isUser)?.content;
  const goal = spec.simulation?.goal;
  return (spec.simulation ? goal || first : first || goal) || '';
}

/** Every rule `spec` breaks, worded as the SDK words them. */
export function specProblems(spec: TestSpec): string[] {
  const problems: string[] = [];
  if (!spec.messages.length && !spec.simulation) {
    problems.push(
      'messages: a test needs at least one message, or a simulation'
    );
  }
  if (spec.simulation && blank(spec.simulation.goal)) {
    problems.push('simulation.goal: a simulation needs a goal');
  }
  problems.push(
    ...simulationProblems(spec.simulation),
    ...orderProblems(spec),
    ...messageProblems(spec.messages),
    ...replyProblems(spec),
    ...metricProblems(spec.metrics)
  );
  return problems;
}

export function userMessage(content = ''): Message {
  return { role: MESSAGE_ROLE.USER, content, files: [] };
}

export function assistantMessage(content = ''): Message {
  return { role: MESSAGE_ROLE.ASSISTANT, content };
}

/** A metric's target on one reply: the turn at `place` (0 for the first). */
export function replyTarget(place: number): MetricTarget {
  return {
    on: METRIC_TARGET.TURN,
    where: [{ field: TURN_ATTRIBUTE.INDEX, op: CONDITION_OP.EQ, value: place }],
    aggregate: 'all',
  };
}

/** The reply a metric is pinned to by `rhesis.turn.index == i`, or null when it isn't. */
export function pinnedPlace(metric: Pick<TestMetric, 'target'>): number | null {
  const condition = metric.target?.where?.find(
    c => c.field === TURN_ATTRIBUTE.INDEX && c.op === CONDITION_OP.EQ
  );
  return typeof condition?.value === 'number' ? condition.value : null;
}

function text(value: string | null | undefined): string | null {
  return blank(value) ? null : (value as string).trim();
}

function cleanReply(reply: ReplyExpect | undefined): ReplyExpect {
  const next: ReplyExpect = {};
  const response = text(reply?.response);
  if (response) next.response = response;
  if (reply?.tool_calls) next.tool_calls = reply.tool_calls;
  const context = (reply?.context ?? []).filter(item => item.trim());
  if (context.length) next.context = context;
  return next;
}

function cleanExpect(spec: TestSpec): Expect {
  const given = new Set(historyPlaces(spec));
  const replies = (spec.expect.replies ?? [])
    .slice(0, userMessages(spec).length)
    .map((reply, place) => (given.has(place) ? {} : cleanReply(reply)));
  // Trailing empty items say nothing.
  while (replies.length && !saysAnything(replies.at(-1))) replies.pop();
  const next: Expect = {};
  if (spec.expect.tool_calls) next.tool_calls = spec.expect.tool_calls;
  if (replies.length) next.replies = replies;
  return next;
}

function cleanSimulation(simulation: Simulation): Simulation {
  return {
    goal: text(simulation.goal),
    restrictions: text(simulation.restrictions),
    scenario: text(simulation.scenario),
    instructions: text(simulation.instructions),
    ...(simulation.contract ? { contract: simulation.contract } : {}),
    min_messages: simulation.min_messages ?? null,
    max_messages: simulation.max_messages,
  };
}

/** The spec as it is saved: text trimmed, blank text dropped, nothing expected of history. */
export function cleanSpec(spec: TestSpec): TestSpec {
  return {
    messages: spec.messages.map(message =>
      isUser(message)
        ? {
            role: message.role,
            content: message.content.trim(),
            files: message.files ?? [],
          }
        : { role: message.role, content: message.content.trim() }
    ),
    simulation: spec.simulation ? cleanSimulation(spec.simulation) : null,
    expect: cleanExpect(spec),
    metrics: spec.metrics,
  };
}
