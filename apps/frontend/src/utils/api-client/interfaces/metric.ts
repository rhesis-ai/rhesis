import type { WithFileAffordances } from '@/types/affordances';
import type { SavedTargetReference } from '@/utils/api-client/interfaces/saved-target';
import { UUID } from 'crypto';
import { TypeLookup } from './type-lookup';
import { Tag } from './tag';
import { PaginationParams } from './pagination';
import { Model } from './model';
import type { TargetAvailability } from '@/constants/endpoint-report';

// 'binary' is returned by the backend (ScoreType.BINARY) but was missing here.
// Note src/constants/score-types.ts deliberately still omits it: that constant
// drives the metric creation form, and offering binary there is a separate change.
export type ScoreType = 'binary' | 'numeric' | 'categorical';

export type ThresholdOperator = '=' | '<' | '>' | '<=' | '>=' | '!=';

/** What a metric judges; the choices and labels come from `GET /metrics/targets`. */
export type MetricTargetOn =
  | 'turn'
  | 'conversation'
  | 'run'
  | 'tool_call'
  | 'retrieval'
  | 'model_call'
  | 'agent'
  | 'guardrail'
  | 'effect'
  | 'span';

export type MetricTargetAggregate = 'all' | 'any' | 'share';

export type MetricTargetAttributeValue = string | number | boolean;

/**
 * One condition a span must meet. `field` is a special field from
 * `GET /metrics/targets` or a span attribute key; `op` one of its operators.
 */
export interface MetricTargetCondition {
  field: string;
  op: string;
  /** Left out for an operator that takes no value; a list for `in`/`not_in`. */
  value?: MetricTargetAttributeValue | MetricTargetAttributeValue[] | null;
}

/** What a per-unit target hands the metric as input and output. */
export interface MetricTargetRead {
  input?: string;
  output?: string;
}

export interface MetricTarget {
  on: MetricTargetOn | string;
  /** Per-span presets only: only spans with this tool, agent or model name. */
  name?: string;
  /** Per-span targets only: only spans inside the agent with this name. */
  within?: string;
  /** Conditions every unit's root span must meet, all of them. */
  where?: MetricTargetCondition[];
  read?: MetricTargetRead;
  aggregate?: MetricTargetAggregate;
  min_share?: number;
}

/** `config` holds the target plus the metric class's own settings. A PUT replaces all of it. */
export interface MetricConfig {
  target?: MetricTarget;
  /** The description the target was read from, kept as a note; never part of the target. */
  target_note?: string | null;
  [key: string]: unknown;
}

/** What a review of a code metric's code found. Written by the server only. */
export interface CodeReview {
  verdict: string;
  findings?: { line?: number | null; reason: string }[];
  /** Why the code was not reviewed. */
  reason?: string | null;
}

/** Body of `POST /metrics/code/try`. */
export interface CodeTryRequest {
  project_id: string;
  code: string;
  target: MetricTarget;
}

export interface CodeTryError {
  type?: string | null;
  message?: string | null;
  /** The line of the user's code, from 1. */
  line?: number | null;
}

/** What the code did on one unit the target picked. */
export interface CodeTryRow {
  /** null for the built-in example. */
  trace_id?: string | null;
  input?: string | null;
  output?: string | null;
  /** null when the code failed. */
  is_successful?: boolean | null;
  reason?: string | null;
  details?: Record<string, unknown> | null;
  stdout?: string;
  error?: CodeTryError | null;
  duration_ms?: number | null;
}

export interface CodeTryResult {
  rows: CodeTryRow[];
  /** The code ran on a built-in example, because no recent trace has what the target picks. */
  example: boolean;
}

/** Body of `POST /metrics/code/generate`. */
export interface CodeGenerateRequest {
  project_id: string;
  description: string;
  target: MetricTarget;
  current_code?: string;
  error?: string;
}

export interface CodeGenerated {
  code: string;
  explanation: string;
}

/** One entry of the target registry, in the backend's order. */
export interface MetricTargetChoice {
  on: MetricTargetOn | string;
  label: string;
  description: string;
  per_span: boolean;
  /** The span type a per-span target judges one by one, e.g. `tool.invoke`. */
  span_kind?: string | null;
  /** One unit in words ("tool call"); null for a target judged once. */
  noun?: string | null;
  noun_plural?: string | null;
}

/** What a condition's operator compares with: `ValueType` in the SDK. */
export type ConditionValueType =
  | 'none'
  | 'number'
  | 'list'
  | 'text'
  | 'pattern';

/** An operator a target condition takes. */
export interface ConditionOperatorChoice {
  op: string;
  takes_value: boolean;
  value_type: ConditionValueType | string;
}

/** A field a condition reads besides span attributes (`kind`, `name`, ...). */
export interface SpecialFieldChoice {
  field: string;
  label: string;
}

/** What `read` may name besides an attribute key or an event (`input`, ...). */
export interface ReaderChoice {
  reader: string;
  label: string;
}

/** `GET /metrics/targets`: the presets, the parts of a condition, and what `read` may name. */
export interface MetricTargetOptions {
  targets: MetricTargetChoice[];
  operators: ConditionOperatorChoice[];
  special_fields: SpecialFieldChoice[];
  readers: ReaderChoice[];
  /** `read` names an event's value with this prefix: `event:ai.retrieval.query`. */
  event_prefix: string | null;
}

/**
 * A metric not saved yet, as the editor holds it: what the preview needs to
 * estimate the cost of judging with it. Fields mean what they mean on
 * `MetricCreate`.
 */
export interface MetricDraft {
  class_name?: string;
  /** The `BackendType` value; `rhesis` when left out. */
  backend_type?: string;
  model_id?: string;
  score_type?: ScoreType;
  min_score?: number;
  max_score?: number;
  threshold?: number;
  threshold_operator?: ThresholdOperator;
  categories?: string[];
  passing_categories?: string[];
  evaluation_prompt?: string;
  evaluation_steps?: string;
  reasoning?: string;
  ground_truth_required?: boolean;
  /** The class's settings, such as `judge_input`. */
  config?: MetricConfig | null;
}

/** Which metric the preview estimates: a saved one, or a draft. */
export type MetricEstimateSubject =
  | { metric_id: string; metric?: never }
  | { metric: MetricDraft; metric_id?: never };

/**
 * Body of `POST /metrics/targets/preview`. `metric_id` and `metric` exclude
 * each other, and `target` may be left out only with `metric_id`, which then
 * previews the saved metric's own target.
 */
export type MetricTargetPreviewRequest = {
  project_id: string;
  traces?: number;
  /** Read only this endpoint's latest traces. */
  endpoint_id?: string;
} & (
  | { target: MetricTarget; metric?: MetricDraft; metric_id?: never }
  | { target?: MetricTarget; metric_id: string; metric?: never }
);

/**
 * What judging the previewed traces with a metric would take. Nulls mean it
 * can't be worked out: no price for the model, or a class whose model calls
 * can't be counted.
 */
export interface MetricTargetEstimate {
  judged_units_per_trace: number;
  model_calls_per_unit: number | null;
  model_calls_per_trace: number | null;
  input_tokens_per_call: number | null;
  output_tokens_per_call: number | null;
  /** `provider/model`. */
  model: string | null;
  cost_usd_per_trace: number | null;
  cost_usd_per_1000_traces: number | null;
  /** Traces where one root span (one turn) holds more units than are judged. */
  capped_traces: number;
  /** Judged units the metric was run on to see which send a prompt. */
  sampled_units: number;
  /** Sampled units it judged without a prompt; they count no call. */
  not_applicable_units: number;
  /** Sampled units whose prompt couldn't be rendered; counted as calls. */
  failed_units: number;
}

/** One unit a previewed target picked, its input and output cut short. */
export interface MetricTargetPreviewSample {
  trace_id: string;
  span_id?: string | null;
  name?: string | null;
  input?: string | null;
  output?: string | null;
  duration_ms?: number | null;
  status?: string | null;
  /** The span's kind, such as `tool.invoke`. */
  kind?: string | null;
  /** Built from what a response reported: its duration is no measurement. */
  reported?: boolean;
}

/** What a target picks in the project's latest traces. */
export interface MetricTargetPreview {
  traces: number;
  matching_traces: number;
  units: number;
  not_applicable_traces: number;
  samples: MetricTargetPreviewSample[];
  /** The preview ran out of time: the counts cover only the `traces` it read. */
  partial?: boolean;
  /** The draft target in words, as `Metric.target_summary` reads, without the pass rule. */
  target_summary?: string | null;
  target_summary_short?: string | null;
  /** The pass rule as a sentence: "At least 90% of tool calls must pass."; null when judged once. */
  pass_rule_summary?: string | null;
  /** A name for the target if it is saved for other metrics to use. */
  suggested_name?: string | null;
  /** With a metric in the request, what judging these traces would take. */
  estimate?: MetricTargetEstimate | null;
}

/**
 * A target in words, from `POST /metrics/targets/words`. They come from the
 * target itself, so nothing is read for them and they never change.
 */
export interface MetricTargetWords {
  /** As `MetricTargetPreview.target_summary` reads, without the pass rule. */
  target_summary: string;
  target_summary_short: string;
  /** The pass rule as a sentence; null for a target judged once. */
  pass_rule_summary?: string | null;
  /** A name for the target if it is saved for other metrics to use. */
  suggested_name?: string | null;
}

/** `POST /metrics/targets/describe`: what to judge, in words. */
export interface MetricTargetDescribeRequest {
  project_id: string;
  description: string;
  /** Read only this endpoint's latest traces. */
  endpoint_id?: string;
  traces?: number;
}

/** How one phrase of a description was read. */
export interface MetricTargetPhraseReading {
  phrase: string;
  /** The phrase as a target words it: "each tool call named `issue_refund`". */
  reading: string;
  matching_traces?: number | null;
  /** What was left out of the phrase, such as a value no span carries. */
  notes: string[];
}

/** A phrase that maps onto nothing the traces carry, and why. */
export interface MetricTargetUnmappedPhrase {
  phrase: string;
  reason: string;
}

/** A target read from a description. */
export interface MetricTargetDescription {
  /** Null when nothing asked for can be judged; `problem` says why. */
  target?: MetricTarget | null;
  target_summary?: string | null;
  readings: MetricTargetPhraseReading[];
  not_mapped: MetricTargetUnmappedPhrase[];
  /** The traces read. */
  traces: number;
  problem?: string | null;
  preview?: MetricTargetPreview | null;
}

/** One of a project's endpoints, and whether it gives a target spans. */
export interface EndpointTargetAvailability {
  endpoint_id: string;
  name: string;
  availability: TargetAvailability;
  /** Recent traces holding what the target picks. */
  traces: number;
  /** Recent traces read; null when reading them ran out of time. */
  recent_traces: number | null;
  /** How to get what the target picks, when it isn't seen or can't be. */
  hint?: string | null;
}

/** `GET /metrics/targets/availability`. */
export interface TargetAvailabilityReport {
  since: string;
  /** At most 20, by name. */
  endpoints: EndpointTargetAvailability[];
  more_endpoints: boolean;
  /** Reading traces ran out of time: availability comes from settings alone. */
  partial: boolean;
}

export interface Metric {
  id: UUID;
  name: string;
  description: string;
  tags: Tag[];
  evaluation_prompt: string;
  evaluation_steps: string;
  reasoning: string;
  score_type: ScoreType;
  min_score?: number;
  max_score?: number;
  categories?: string[]; // List of valid categories for categorical metrics
  passing_categories?: string[]; // Categories that indicate pass
  threshold?: number;
  threshold_operator?: ThresholdOperator;
  explanation: string;
  ground_truth_required: boolean;
  /** Whether evaluating needs retrieved context alongside input and output. */
  context_required?: boolean;
  /** The implementing class, e.g. a framework metric's DeepEvalAnswerRelevancy. */
  class_name?: string | null;
  evaluation_examples?: string;
  config?: MetricConfig | null;
  /** Targets this metric can take, in registry order; null when unknown. */
  supported_targets?: string[] | null;
  /**
   * What the metric judges, in words, names in backticks: "each tool call named
   * `issue_refund`". A card puts "on " in front of the short form.
   */
  target_summary?: string | null;
  target_summary_short?: string | null;
  organization_id?: UUID;
  /** The saved target the metric follows: its config.target is that target plus its own pass rule. */
  saved_target_id?: UUID | null;
  saved_target?: SavedTargetReference | null;

  // References (now always included from backend)
  metric_type: TypeLookup;
  backend_type: TypeLookup;
  model_id?: UUID;
}

/** A created or updated metric, with what the write noticed but didn't refuse. */
export interface MetricSaved extends Metric {
  /** Such as a condition on an attribute key no recent span carries. */
  warnings?: string[];
}

export interface MetricCreate {
  name: string;
  description?: string;
  tags: string[];
  evaluation_prompt: string;
  evaluation_steps?: string;
  evaluation_examples?: string;
  reasoning?: string;
  score_type: ScoreType;
  min_score?: number;
  max_score?: number;
  reference_score?: string; // @deprecated: kept for transition, use categories instead
  categories?: string[]; // List of valid categories for categorical metrics
  passing_categories?: string[]; // Categories that indicate pass
  threshold?: number;
  threshold_operator?: ThresholdOperator;
  explanation: string;
  ground_truth_required?: boolean;
  /** The SDK class a built-in metric is made from, such as a rule's. */
  class_name?: string;
  config?: MetricConfig | null;
  // ID-based fields (preferred for frontend)
  metric_type_id?: UUID;
  backend_type_id?: UUID;
  status_id?: UUID;
  assignee_id?: UUID;
  owner_id?: UUID;
  model_id?: UUID;
  // String-based fields (for SDK compatibility)
  metric_type?: string;
  backend_type?: string;
  /** The saved target to follow. */
  saved_target_id?: UUID;
}

export interface MetricUpdate {
  name?: string;
  description?: string;
  tags?: Tag[];
  evaluation_prompt?: string;
  evaluation_steps?: string;
  evaluation_examples?: string;
  reasoning?: string;
  score_type?: ScoreType;
  min_score?: number;
  max_score?: number;
  reference_score?: string; // @deprecated: kept for transition, use categories instead
  categories?: string[]; // List of valid categories for categorical metrics
  passing_categories?: string[]; // Categories that indicate pass
  threshold?: number;
  threshold_operator?: ThresholdOperator;
  explanation?: string;
  ground_truth_required?: boolean;
  config?: MetricConfig | null;
  metric_type_id?: UUID;
  backend_type_id?: UUID;
  status_id?: UUID;
  assignee_id?: UUID;
  owner_id?: UUID;
  /** null puts the metric back on the default model. */
  model_id?: UUID | null;
  /** The saved target to follow; null detaches the metric, keeping a copy of the conditions. */
  saved_target_id?: UUID | null;
}

export interface RequirementReference {
  id: UUID;
  name: string;
  description?: string;
  // Add other essential requirement fields as needed
}

export interface MetricDetail extends Metric, WithFileAffordances {
  requirements?: RequirementReference[];
  model?: Model;
  /** Set by the list endpoint only; null elsewhere. */
  tuning_cases_count?: number | null;
  /** Set by GET /metrics/{id} only: target keys no recent span carries. */
  target_warnings?: string[] | null;
}

export interface MetricQueryParams extends PaginationParams {
  status?: string;
  type?: string;
  /**
   * OData $select expression -- comma-separated top-level field names to
   * return (id is always included). Trims the response to only what the
   * caller renders; see backend utils/odata.py::apply_select.
   */
  $select?: string;
  /** Comma-separated target `on` values, such as `turn,conversation`. */
  target?: string;
}
