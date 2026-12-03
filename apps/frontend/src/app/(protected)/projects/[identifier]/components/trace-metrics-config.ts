import type { MetricTargetCondition } from '@/utils/api-client/interfaces/metric';

/** The project attribute that holds its trace metrics setting. */
export const TRACE_METRICS_ATTRIBUTE = 'trace_metrics';

/** Keys of the setting's dict form, mirroring the backend `TraceMetricsKey`. */
export const TRACE_METRICS_KEY = {
  ENABLED: 'enabled',
  METRIC_IDS: 'metric_ids',
  SAMPLING_RATE: 'sampling_rate',
  FILTER: 'filter',
} as const;

export const FULL_SAMPLING_PERCENT = 100;

/** A project's trace metrics setting. It may be stored as a plain list of metric ids. */
export interface TraceMetricsConfig {
  [TRACE_METRICS_KEY.ENABLED]?: boolean;
  [TRACE_METRICS_KEY.METRIC_IDS]: string[];
  /** Share of production traces evaluated, 0 to 1. */
  [TRACE_METRICS_KEY.SAMPLING_RATE]?: number;
  /** Conditions a turn's root span must meet to be evaluated. */
  [TRACE_METRICS_KEY.FILTER]?: MetricTargetCondition[];
  [key: string]: unknown;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/** The setting in its dict form, whichever form is stored. */
export function traceMetricsConfig(
  attributes: Record<string, unknown> | null | undefined
): TraceMetricsConfig {
  const raw = attributes?.[TRACE_METRICS_ATTRIBUTE];
  if (Array.isArray(raw)) {
    return { [TRACE_METRICS_KEY.METRIC_IDS]: raw.map(String) };
  }
  if (!isRecord(raw)) return { [TRACE_METRICS_KEY.METRIC_IDS]: [] };
  const ids = raw[TRACE_METRICS_KEY.METRIC_IDS];
  const filter = raw[TRACE_METRICS_KEY.FILTER];
  return {
    ...raw,
    [TRACE_METRICS_KEY.METRIC_IDS]: Array.isArray(ids) ? ids.map(String) : [],
    [TRACE_METRICS_KEY.FILTER]: Array.isArray(filter)
      ? (filter as MetricTargetCondition[])
      : undefined,
  };
}

/** A change to the setting, or one worked out from the setting as last saved. */
export type TraceMetricsChange =
  | Partial<TraceMetricsConfig>
  | ((current: TraceMetricsConfig) => Partial<TraceMetricsConfig>);

/** The attributes with the setting changed, written in its dict form and keeping its other keys. */
export function withTraceMetricsConfig(
  attributes: Record<string, unknown> | null | undefined,
  change: TraceMetricsChange
): Record<string, unknown> {
  const current = traceMetricsConfig(attributes);
  const config: TraceMetricsConfig = {
    ...current,
    ...(typeof change === 'function' ? change(current) : change),
  };
  if (!config[TRACE_METRICS_KEY.FILTER]?.length) {
    delete config[TRACE_METRICS_KEY.FILTER];
  }
  const rate = config[TRACE_METRICS_KEY.SAMPLING_RATE];
  if (rate === undefined || rate >= 1) {
    delete config[TRACE_METRICS_KEY.SAMPLING_RATE];
  }
  return { ...(attributes ?? {}), [TRACE_METRICS_ATTRIBUTE]: config };
}

/** The sampling rate as a whole percent, 100 when unset. */
export function samplingPercent(config: TraceMetricsConfig): number {
  const rate = config[TRACE_METRICS_KEY.SAMPLING_RATE];
  if (typeof rate !== 'number' || !Number.isFinite(rate)) {
    return FULL_SAMPLING_PERCENT;
  }
  const clamped = Math.min(Math.max(rate, 0), 1);
  return Math.round(clamped * FULL_SAMPLING_PERCENT);
}

/** A typed percent as the stored rate, or null unless it is a whole number from 0 to 100. */
export function samplingRateFromPercent(text: string): number | null {
  if (!text.trim()) return null;
  const percent = Number(text);
  if (
    !Number.isInteger(percent) ||
    percent < 0 ||
    percent > FULL_SAMPLING_PERCENT
  ) {
    return null;
  }
  return percent / FULL_SAMPLING_PERCENT;
}
