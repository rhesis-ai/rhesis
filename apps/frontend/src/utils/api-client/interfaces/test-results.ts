import type {
  MessageRole,
  MessageSource,
  ReplyExpect,
  TestSpec,
} from '@/utils/api-client/interfaces/test-spec';
import { UUID } from 'crypto';
import type { AnnotationSummaryEntry } from './annotation';
import type { StatusReference } from './status';
import { Tag } from './tag';
import { FileResponse } from './file';
import type { WithPermittedActions } from '@/types/affordances';
import type { Execution, Verdict } from '@/constants/outcomes';
import type { RelevantSpan, StoredMetricResult } from './metric-results';

// Override marker added by backend when a human annotation changes a metric or turn value
export interface OverrideMarker {
  /** The automated verdict; null when the judge reached none (a carried copy's new judge). */
  original_value: boolean | null;
  /** Set when a re-score carried a reviewer's verdict over: the result it came from. */
  carried_from?: string;
}

// Metric interfaces
export interface MetricResult {
  score: number | string;
  reason: string;
  backend: string;
  threshold?: number;
  description: string;
  /** null when the metric could not reach a verdict (inconclusive). */
  is_successful: boolean | null;
  override?: OverrideMarker;
  /** Set when the metric could not be evaluated. */
  error?: string;
  /** Exchanges (numbered from 1) the judge based its verdict on. */
  relevant_turns?: number[];
  /** Goal Achievement's breakdown, when this result came from a re-score. */
  criteria_evaluations?: CriterionEvaluation[];
  /** Set when the metric's target matched nothing in the trace; `reason` says why. */
  not_applicable?: boolean;
  /** Set when the metric ran but could not reach a verdict. */
  inconclusive?: boolean;
  /** The target's `on`: `turn`, `conversation`, `tool_call`, ... */
  target?: string;
  /** Per-unit targets: how many units the target matched, judged or not. */
  matched?: number;
  /** Per-unit targets: how many judged units passed. */
  passed?: number;
  /** Per-unit targets: the plural noun of the units ("retrievals"). */
  label?: string;
  /** Per-unit targets: one row per judged unit, at most 25. */
  spans?: UnitResult[];
  /** A rule's measured value. */
  measured?: unknown;
  /** What a rule compared the measured value with. */
  expected?: unknown;
  /** The spans a judge reading the trace cited; absent on older results. */
  relevant_spans?: RelevantSpan[];
}

/** One span or turn a per-unit metric judged, as stored in the metric's `spans`. */
export interface UnitResult {
  span_id: string;
  /** Absent on rows stored before units carried their trace. */
  trace_id?: string;
  /** The tool, agent or model name, else the span name. */
  name?: string;
  kind?: string;
  /** The innermost agent the unit runs inside. */
  agent?: string;
  /** Reply units: the reply's place, 0 for the first. */
  turn?: number;
  score?: number | string | null;
  /** null when not applicable or inconclusive. */
  is_successful: boolean | null;
  reason?: string | null;
  not_applicable?: boolean;
  measured?: unknown;
  expected?: unknown;
  /** The spans the judge cited for this unit. */
  relevant_spans?: RelevantSpan[];
}

export interface TestMetrics {
  metrics: {
    [key: string]: MetricResult;
  };
  execution_time: number;
}

/** Why a conversation ended, mirroring the SDK's `StopReason`. */
export const STOP_REASON = {
  SCRIPT_ENDED: 'script_ended',
  GOAL_ACHIEVED: 'goal_achieved',
  GOAL_FAILED: 'goal_failed',
  MAX_MESSAGES: 'max_messages',
  TIMEOUT: 'timeout',
  ERROR: 'error',
} as const;
export type StopReason = (typeof STOP_REASON)[keyof typeof STOP_REASON];

/** Why a result is an Error, mirroring the SDK's `ErrorKind`. */
export const ERROR_KIND = {
  NOT_RUN: 'not_run',
  ENDPOINT: 'endpoint',
  SIMULATION: 'simulation',
  RUN: 'run',
  JUDGING: 'judging',
} as const;
export type ErrorKind = (typeof ERROR_KIND)[keyof typeof ERROR_KIND];

/** A call to the endpoint that failed, as the invoker reported it. */
export interface EndpointFailure {
  /** The target's own words when it gave any, else the invoker's. */
  message: string;
  /** `http_error`, `network_error`, `sdk_timeout` and the like. */
  error_type?: string | null;
  status_code?: number | null;
  reason?: string | null;
  /** The target's response body, usually where the real reason is. */
  response_content?: string | null;
  details?: Record<string, unknown> | null;
}

/** A file sent with a user message. */
export interface SentFile {
  /** Absent on files recorded before results kept their ids. */
  id?: string | null;
  filename: string;
  content_type?: string | null;
}

/** One message of the run. A user message and its reply share a `place`. */
export interface OutputMessage {
  role: MessageRole;
  /** The exchange it belongs to; users see `place + 1`. */
  place: number;
  /** Who wrote the exchange's user message; its reply carries the same. */
  source: MessageSource;
  /** Null on a reply that failed. */
  content?: string | null;
  /** User messages only. */
  files?: SentFile[];
  span_id?: string | null;
  context?: unknown[] | null;
  metadata?: Record<string, unknown> | null;
  tool_calls?: Array<Record<string, unknown>> | null;
  /** The response mapping's other fields. */
  fields?: Record<string, unknown> | null;
  /** Penelope's reasoning, on the user messages she wrote. */
  reasoning?: string | null;
  /** On a reply that failed. */
  error?: EndpointFailure | null;
}

/** Why a result is an Error. */
export interface RunError {
  kind: ErrorKind;
  /** For the user. */
  message: string;
  /** The exchange that failed; its reply's `error` holds the details. */
  place?: number | null;
  /** An endpoint failure with no turn recorded for it. */
  failure?: EndpointFailure | null;
}

/** What Penelope reports besides the messages she wrote. */
export interface SimulationSummary {
  findings?: string[];
  model?: Record<string, unknown> | null;
}

/**
 * What a result stores about its run (`test_result.test_output`), mirroring the SDK's
 * `TestOutput`. `__tests__/test-spec.test.ts` checks the keys against its JSON Schema.
 */
export interface TestOutput {
  messages: OutputMessage[];
  stop_reason: StopReason;
  /** Set when the result is an Error; nothing is judged then. */
  error?: RunError | null;
  trace_id?: string | null;
  /** Only on results judged from a trace stored in another project. */
  trace_project_id?: string | null;
  conversation_id?: string | null;
  simulation?: SimulationSummary | null;
  version_info?: Record<string, unknown> | null;
}

/**
 * One exchange as the conversation views show it: a user message and its reply, from a
 * result's messages or read from a trace's spans, with what its span and its test add.
 */
export interface ConversationTurn {
  /** Its place; users see `index + 1`. */
  index: number;
  /** What users see: `index + 1`. */
  turn: number;
  /** Absent on a span that doesn't say who wrote it. */
  source?: MessageSource;
  /** The user message. */
  input: string;
  /** The reply; absent when the call failed. */
  reply?: string | null;
  files?: SentFile[];
  span_id?: string | null;
  context?: unknown[] | null;
  metadata?: Record<string, unknown> | null;
  tool_calls?: Array<Record<string, unknown>> | null;
  fields?: Record<string, unknown> | null;
  reasoning?: string | null;
  error?: EndpointFailure | null;
  /** The user message's files read from its span, which can be downloaded. */
  span_files?: FileResponse[];
  /** What the test expected of this turn, from the test as it ran. */
  expected?: ReplyExpect | null;
}

/**
 * One Goal Achievement criterion and whether the target met it. Contract-scored runs judge the
 * contract's criteria (see schemas/evaluation_contract.py); goal-only runs judge criteria the
 * judge derived from the goal, which are always `required`.
 */
export interface CriterionEvaluation {
  criterion: string;
  kind: 'required' | 'prohibited';
  met: boolean;
  evidence: string;
  relevant_turns: number[];
}

export interface TestRun {
  id: UUID;
  name?: string;
}

// Reference interfaces for nested objects in TestReference
export interface RequirementReference {
  id: UUID;
  name: string;
  description?: string;
}

export interface TestReference {
  id: UUID;
  requirement?: RequirementReference;
}

// Base interface for test results
export interface TestResultBase {
  test_run_id?: UUID;
  test_id?: UUID;
  // Source of truth for pass/fail/error -- see constants/outcomes.ts and the
  // backend's app/outcomes.py. Always present; `verdict` is set only when
  // `execution === 'ok'`.
  execution: Execution;
  verdict: Verdict | null;
  test_metrics?: TestMetrics;
  test_output?: TestOutput;
  /** The test as it ran. Later edits to the test don't change it. */
  test_spec?: TestSpec | null;
}

export type TestResultCreate = TestResultBase;

export type TestResultUpdate = Partial<TestResultBase>;

export interface TestResult extends TestResultBase, WithPermittedActions {
  id: UUID;
  /** The result's project, which its traces belong to. */
  project_id?: string | null;
  created_at: string;
  updated_at: string;
  /** Newest entity-level annotation, embedded so grids stay synchronous. */
  last_annotation?: AnnotationSummaryEntry;
  /** False when the newest entity-level annotation disagrees with automation. */
  matches_annotation?: boolean;
  /** Newest annotation per target, keyed `target_type` or `target_type:reference`. */
  annotation_summary?: Record<string, AnnotationSummaryEntry>;
}

export interface TestResultDetail extends TestResult {
  status?: StatusReference;
  test_run?: TestRun;
  test?: TestReference;
  tags?: Tag[];
  counts?: {
    comments: number;
    tasks: number;
  };
  /** The trace of the result's first root span. */
  trace_id?: string | null;
  /**
   * Stored rows: one per metric, plus one per judged span or turn. Always on a single
   * result's read; a list has them only with `include_metric_results=true`.
   */
  metric_results?: StoredMetricResult[];
}

// Shared pass/fail counts used by Insights UI and test-run summary cards.
export interface PassFailStats {
  total: number;
  passed: number;
  failed: number;
  /** Null when there was nothing to rate, which is not the same as 0%. */
  pass_rate: number | null;
}
