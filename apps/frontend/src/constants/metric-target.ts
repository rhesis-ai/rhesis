import type { MetricTargetOn } from '@/utils/api-client/interfaces/metric';

/**
 * Target `on` values the UI treats specially. The presets come from
 * `GET /metrics/targets`; `span` is not one of them (the presets are short forms
 * of it), so the builder offers it on its own as "Custom spans".
 */
export const METRIC_TARGET = {
  TURN: 'turn',
  CONVERSATION: 'conversation',
  RUN: 'run',
  TOOL_CALL: 'tool_call',
  RETRIEVAL: 'retrieval',
  MODEL_CALL: 'model_call',
  AGENT: 'agent',
  GUARDRAIL: 'guardrail',
  EFFECT: 'effect',
  SPAN: 'span',
} as const satisfies Record<string, MetricTargetOn>;
