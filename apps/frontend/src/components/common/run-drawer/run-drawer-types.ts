import type { UUID } from 'crypto';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';

export const METRIC_MODE = {
  TEST_SET: 'use_test_set',
  REQUIREMENT: 'use_requirement',
  CUSTOM: 'define_custom',
} as const;
export type MetricMode = (typeof METRIC_MODE)[keyof typeof METRIC_MODE];

export const SCORING_TARGET = { FRESH: 'fresh', REUSE: 'reuse' } as const;
export type ScoringTarget =
  (typeof SCORING_TARGET)[keyof typeof SCORING_TARGET];

// Defined with the other run constants, since the settings rows that read a
// finished run's mode need the same names the drawer offers.
export { EXECUTION_MODE } from '@/constants/test-runs';
export type { ExecutionMode } from '@/constants/test-runs';

/** When the run starts: now, once at a set time, or on a repeating schedule. */
export const RUN_WHEN = { NOW: 'now', ONCE: 'once', REPEAT: 'repeat' } as const;
export type RunWhen = (typeof RUN_WHEN)[keyof typeof RUN_WHEN];

export const RUN_WHEN_LABEL: Record<RunWhen, string> = {
  [RUN_WHEN.NOW]: 'Now',
  [RUN_WHEN.ONCE]: 'Once, later',
  [RUN_WHEN.REPEAT]: 'Repeat',
};

/** Whether a test needs any of the chosen tags, or every one of them. */
export const TAG_MATCH = { ANY: 'any', ALL: 'all' } as const;
export type TagMatch = (typeof TAG_MATCH)[keyof typeof TAG_MATCH];

/** What a new run covers: one picked test set, or every set carrying a tag. */
/** `SETS`: a list fixed when you press the button. `TAG`: a rule, re-read at
 * each run time, so a set tagged later joins. One or several sets is not a
 * distinction worth a control: it is just how many you picked. */
export const RUN_TARGET = { SETS: 'sets', TAG: 'tag' } as const;
export type RunTarget = (typeof RUN_TARGET)[keyof typeof RUN_TARGET];

export interface SelectedMetric {
  id: UUID;
  name: string;
  /** Targets the metric can take; null or missing when unknown. */
  supportedTargets?: string[] | null;
  /** The metric's saved target `on`, shown as the default. */
  savedTarget?: string | null;
  /** A re-score's own target for this metric, in place of the saved one. A re-run keeps
   * the earlier run's whole target, a name or conditions included. */
  target?: MetricTarget;
}
