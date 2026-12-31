import type {
  CodeReview,
  MetricConfig,
} from '@/utils/api-client/interfaces/metric';

/** The SDK class of a metric that is Python code written on the platform. */
export const CODE_METRIC_CLASS = 'CodeMetric';

/** The largest code the API takes, in bytes; the SDK's `MAX_CODE_BYTES`. */
export const MAX_CODE_BYTES = 20_000;

/** The longest description code is written from; the backend's `CODE_DESCRIPTION_MAX_LENGTH`. */
export const CODE_DESCRIPTION_MAX_LENGTH = 2000;

export const CODE_VERDICT = {
  OK: 'ok',
  SUSPICIOUS: 'suspicious',
  NOT_REVIEWED: 'not_reviewed',
} as const;

export const STARTER_CODE = `def evaluate(input, output, trace, expectations):
    answered = bool(output and output.strip())
    return {
        "score": answered,  # True or False
        "reason": "There is an answer." if answered else "The answer is empty.",  # optional
    }
`;

/**
 * A metric written as code on the platform. A metric synced from an SDK
 * function has the same type, but its code lives in the user's own process.
 */
export function isCodeMetric(metric: { class_name?: string | null }): boolean {
  return metric.class_name === CODE_METRIC_CLASS;
}

/** What the browser can tell is wrong with the code; the API checks the rest. */
export function codeError(code: string): string | null {
  if (!code.trim()) return 'Code is required';
  if (new TextEncoder().encode(code).length > MAX_CODE_BYTES) {
    return `The code is too long: at most ${MAX_CODE_BYTES / 1000} KB`;
  }
  if (!/^def\s+evaluate\s*\(/m.test(code)) {
    return 'The code needs a function called evaluate';
  }
  return null;
}

export function codeOf(config?: MetricConfig | null): string {
  return typeof config?.code === 'string' ? config.code : '';
}

/** The review stored with the code, or null for code saved without one. */
export function codeReviewOf(config?: MetricConfig | null): CodeReview | null {
  const review = config?.code_review;
  return review && typeof review === 'object' && 'verdict' in review
    ? (review as CodeReview)
    : null;
}
