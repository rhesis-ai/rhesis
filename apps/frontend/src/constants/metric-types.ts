/** Metric type values, matching the backend's `MetricType` lookups. */
export const METRIC_TYPES = {
  JUDGE: 'judge',
  RULE: 'rule',
  CODE: 'code',
  FRAMEWORK: 'framework',
} as const;

export type MetricTypeValue = (typeof METRIC_TYPES)[keyof typeof METRIC_TYPES];

/** How the app names each metric type: create menu, new metric page, list and filters. */
export const METRIC_TYPE_LABELS: Record<MetricTypeValue, string> = {
  [METRIC_TYPES.JUDGE]: 'LLM-as-a-Judge',
  [METRIC_TYPES.RULE]: 'Rule-based check',
  [METRIC_TYPES.CODE]: 'Custom code',
  [METRIC_TYPES.FRAMEWORK]: 'Framework',
};

export function isRuleMetric(metric: {
  metric_type?: { type_value?: string | null } | null;
}): boolean {
  return metric.metric_type?.type_value === METRIC_TYPES.RULE;
}
