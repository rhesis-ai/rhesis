import type { MetricTarget } from '@/utils/api-client/interfaces/metric';
import type { SavedTargetReference } from '@/utils/api-client/interfaces/saved-target';
import { METRIC_TYPES } from '@/constants/metric-types';

/** Query params a link to the new-metric form can bring a target in. */
export const NEW_METRIC_PARAM = {
  /** A saved target's id: the new metric follows it. */
  SAVED_TARGET: 'saved_target',
  /** A target as JSON. */
  TARGET: 'target',
} as const;

/** The target a new metric starts with. */
export interface NewMetricInitialTarget {
  target: MetricTarget;
  savedTarget?: SavedTargetReference;
}

/** A new judge metric starting on `target`, or following a saved target. */
export function newMetricHref(start: {
  target?: MetricTarget;
  savedTargetId?: string;
}): string {
  const params = new URLSearchParams({ type: METRIC_TYPES.CUSTOM_PROMPT });
  if (start.savedTargetId) {
    params.set(NEW_METRIC_PARAM.SAVED_TARGET, start.savedTargetId);
  } else if (start.target) {
    params.set(NEW_METRIC_PARAM.TARGET, JSON.stringify(start.target));
  }
  return `/metrics/new?${params.toString()}`;
}
