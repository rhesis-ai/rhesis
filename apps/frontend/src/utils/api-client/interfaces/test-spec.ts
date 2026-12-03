/**
 * The shape of a test, mirroring `rhesis.sdk.spec` (`TestSpec`, `Turn`, `Expect`,
 * `Simulation`, `TestMetric`, `TestOutput`, `MetricResultKey`). The SDK's JSON Schema,
 * `tests/fixtures/test_spec.schema.json`, is the source; `__tests__/test-spec.test.ts`
 * checks these types' keys against it and the rules below against its fixtures.
 */

import type { ExpectedToolCall } from './expected-tool-calls';
import type {
  MetricTarget,
  ScoreType,
  ThresholdOperator,
} from './metric';

/** The most turns a test can write, and the most a simulation can run. */
export const MAX_TURNS = 50;
/** A simulation's turn limit when the test doesn't set one. */
export const DEFAULT_MAX_TURNS = 10;
export const MAX_GOAL_LENGTH = 5000;
export const MAX_SCENARIO_LENGTH = 5000;
/** The longest `instructions` and `restrictions` can be. */
export const MAX_GUIDANCE_LENGTH = 10000;

/** Who produced a turn, stamped on its root span as `rhesis.turn.source`. */
export const TURN_SOURCE = {
  SCRIPT: 'script',
  GIVEN: 'given',
  SIMULATED: 'simulated',
} as const;
export type TurnSource = (typeof TURN_SOURCE)[keyof typeof TURN_SOURCE];

/** Span attributes the executor stamps on each turn's root span. */
export const TURN_ATTRIBUTE = {
  INDEX: 'rhesis.turn.index',
  SOURCE: 'rhesis.turn.source',
} as const;

/** How a test runs, derived from its shape. Not stored. */
export const FACET = {
  SCRIPTED: 'scripted',
  SIMULATED: 'simulated',
} as const;
export type Facet = (typeof FACET)[keyof typeof FACET];

export interface Expect {
  /** Turn only: the expected answer. */
  response?: string | null;
  /** On a turn, that turn's calls; on the test, the conversation's. [] expects none. */
  tool_calls?: ExpectedToolCall[] | null;
  /** Test only. */
  goal?: string | null;
  /** Test only. */
  restrictions?: string | null;
  /** Test only: the evaluation contract interpreted from the goal and restrictions. */
  contract?: Record<string, unknown> | null;
}

export interface Simulation {
  instructions?: string | null;
  scenario?: string | null;
  /** Turns before Penelope may stop early. Null: 80% of `max_turns`. */
  min_turns?: number | null;
  max_turns?: number;
}

export interface Turn {
  input: string;
  /** File ids sent with this turn. */
  files?: string[];
  /** Set, even to "", the turn is given history: written into the trace, never sent. */
  reply?: string | null;
  expect?: Expect;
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
  turns: Turn[];
  simulation?: Simulation | null;
  expect: Expect;
  metrics: TestMetric[];
}

/** What a result stores about its run (`test_result.test_output`). */
export interface TestRunOutput {
  trace_id?: string | null;
  /** Why the conversation ended: the script ran out, or Penelope's reason. */
  stop_reason?: string | null;
  /** Penelope's findings and model info, when the test simulates. */
  simulation?: Record<string, unknown> | null;
  version_info?: Record<string, unknown> | null;
}

/** What makes a stored metric result unique. */
export interface MetricResultKey {
  metric_id: string;
  /** Null for live production scoring. */
  test_run_id?: string | null;
  trace_id: string;
  subject_span_id?: string | null;
  /** The judged unit's place in order (a turn's index); null on the combined row. */
  unit_index?: number | null;
}

/** Expect fields that sit only on the test, never on a turn. */
export const TEST_ONLY_EXPECT = ['goal', 'restrictions', 'contract'] as const;
