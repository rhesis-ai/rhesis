// Kept apart from NewMetricForm so the route's loading view can draw the same
// header and stepper without pulling the form in.

import {
  METRIC_TYPES,
  METRIC_TYPE_LABELS,
  type MetricTypeValue,
} from '@/constants/metric-types';

export const NEW_METRIC_STEPS = [
  'Metric Information and Criteria',
  'Confirmation',
];

export const NEW_METRIC_TITLE = 'Create Metric';

/** The line under the title for a `?type=` value. An unknown type gets the judge's form. */
export function newMetricTypeLabel(type: string | null): string {
  return (
    METRIC_TYPE_LABELS[type as MetricTypeValue] ??
    METRIC_TYPE_LABELS[METRIC_TYPES.CUSTOM_PROMPT]
  );
}
