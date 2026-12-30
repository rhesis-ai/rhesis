/**
 * The shape of a test, mirroring `rhesis.sdk.spec` (`TestSpec`, `Message`, `Expect`,
 * `ReplyExpect`, `Simulation`, `TestMetric`). The SDK's JSON Schema,
 * `tests/fixtures/test_spec.schema.json`, is the source; `__tests__/test-spec.test.ts`
 * checks these types' keys against it and the rules below against its fixtures.
 */

import type { ExpectedToolCall } from './expected-tool-calls';
import type { MetricTarget, ScoreType, ThresholdOperator } from './metric';

/** The most user messages a test can write, and the most a simulation can send. */
export const MAX_MESSAGES = 50;
/** A simulation's message limit when the test doesn't set one. */
export const DEFAULT_MAX_MESSAGES = 10;
export const MAX_GOAL_LENGTH = 5000;
export const MAX_SCENARIO_LENGTH = 5000;
/** The longest `instructions` and `restrictions` can be. */
export const MAX_GUIDANCE_LENGTH = 10000;

export const MESSAGE_ROLE = {
  USER: 'user',
  ASSISTANT: 'assistant',
} as const;
export type MessageRole = (typeof MESSAGE_ROLE)[keyof typeof MESSAGE_ROLE];

/** Who wrote an exchange's user message, stamped on its root span as `rhesis.turn.source`. */
export const MESSAGE_SOURCE = {
  SCRIPT: 'script',
  GIVEN: 'given',
  SIMULATED: 'simulated',
} as const;
export type MessageSource =
  (typeof MESSAGE_SOURCE)[keyof typeof MESSAGE_SOURCE];

/** Span attributes the executor stamps on each exchange's root span. Telemetry keeps "turn". */
export const TURN_ATTRIBUTE = {
  INDEX: 'rhesis.turn.index',
  SOURCE: 'rhesis.turn.source',
} as const;

/**
 * One written message. A user message is sent, unless an assistant message follows it:
 * then both are history, handed to the endpoint and never sent.
 */
export interface Message {
  role: MessageRole;
  content: string;
  /** File ids sent with a user message. */
  files?: string[];
}

/** What one reply should be. */
export interface ReplyExpect {
  response?: string | null;
  /** The reply's calls, in order. [] expects none; absent says nothing. */
  tool_calls?: ExpectedToolCall[] | null;
  /** Texts the documents retrieved for the reply should contain. */
  retrievals?: string[] | null;
}

/** Reference values: the whole test's tool calls, and each reply's by place. */
export interface Expect {
  tool_calls?: ExpectedToolCall[] | null;
  /** Item i is the reply to user message i (history ones counted). */
  replies?: ReplyExpect[];
}

export interface Simulation {
  /** Required when there is a simulation. */
  goal?: string | null;
  restrictions?: string | null;
  /** Shown as "Situation". */
  scenario?: string | null;
  /** How Penelope plays the user. */
  instructions?: string | null;
  /** The evaluation contract interpreted from the goal and restrictions. */
  contract?: Record<string, unknown> | null;
  /** Messages Penelope sends before she may stop early. Null: 80% of `max_messages`. */
  min_messages?: number | null;
  max_messages?: number;
}

export interface TestMetric {
  id: string;
  name: string;
  class_name: string;
  backend?: string;
  description?: string | null;
  score_type?: ScoreType | null;
  metric_type?: string | null;
  explanation?: string | null;
  requires_ground_truth?: boolean | null;
  requires_context?: boolean | null;
  threshold?: number | null;
  threshold_operator?: ThresholdOperator | null;
  min_score?: number | null;
  max_score?: number | null;
  categories?: string[] | null;
  passing_categories?: string[] | null;
  reference_score?: string | null;
  evaluation_prompt?: string | null;
  evaluation_steps?: string | null;
  reasoning?: string | null;
  evaluation_examples?: string | null;
  parameters?: Record<string, unknown> | null;
  /** Null takes the metric's default target. */
  target?: MetricTarget | null;
}

export interface TestSpec {
  messages: Message[];
  simulation?: Simulation | null;
  expect: Expect;
  metrics: TestMetric[];
}
