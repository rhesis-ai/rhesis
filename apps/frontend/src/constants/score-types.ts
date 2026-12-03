/**
 * Score type constants matching the backend ScoreType enum
 */
export const SCORE_TYPES = {
  NUMERIC: 'numeric',
  CATEGORICAL: 'categorical',
} as const;

/**
 * Type for score type values
 */
export type ScoreTypeValue = (typeof SCORE_TYPES)[keyof typeof SCORE_TYPES];

export const SCORE_TYPE_LABELS: Record<ScoreTypeValue, string> = {
  [SCORE_TYPES.NUMERIC]: 'Numeric',
  [SCORE_TYPES.CATEGORICAL]: 'Categorical',
};

/** The comparisons a numeric threshold can pass on, in the order they're offered. */
export const THRESHOLD_OPERATORS = ['>=', '>', '<=', '<', '=', '!='] as const;
