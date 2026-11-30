/**
 * Canonical metered-resource identifiers. Mirrors the backend
 * `QuotaResource` enum in
 * `apps/backend/src/rhesis/backend/app/quota/__init__.py`. Keep in sync
 * when adding new metered resources.
 *
 * Uses a `const` object plus derived union type (idiomatic modern TS) so
 * values survive to runtime and typos in call sites surface as compile
 * errors, same pattern as `FeatureName`.
 */
export const QuotaResource = {
  TEST_EXECUTIONS: 'test_executions',
  TRACING_SPANS: 'tracing_spans',
  TEST_GENERATION: 'test_generation',
  MODEL_TOKENS: 'model_tokens',
  SEATS: 'seats',
  PROJECTS: 'projects',
  ENDPOINTS: 'endpoints',
} as const;

export type QuotaResource = (typeof QuotaResource)[keyof typeof QuotaResource];

/**
 * Human-readable labels for the usage dashboard.
 *
 * TEST_EXECUTIONS counts each test executed, not each run: a run can hold
 * 5 tests or 500. Don't label it "Test Runs".
 */
export const QUOTA_RESOURCE_LABELS: Record<QuotaResource, string> = {
  [QuotaResource.TEST_EXECUTIONS]: 'Test Executions',
  [QuotaResource.TRACING_SPANS]: 'Tracing Spans',
  [QuotaResource.TEST_GENERATION]: 'Test Generation',
  [QuotaResource.MODEL_TOKENS]: 'Model Tokens',
  [QuotaResource.SEATS]: 'Seats',
  [QuotaResource.PROJECTS]: 'Projects',
  [QuotaResource.ENDPOINTS]: 'Endpoints',
};

/**
 * How a resource counts toward its quota, where that is not obvious from its
 * label. Shown under its meter on the usage page when the meter has a limit. The model-token rate is
 * `CACHE_READ_WEIGHT` in apps/backend/src/rhesis/backend/app/utils/usage_tracking.py.
 */
export const QUOTA_RESOURCE_NOTES: Partial<Record<QuotaResource, string>> = {
  [QuotaResource.MODEL_TOKENS]: 'Tokens read from a prompt cache count at 10%',
};

/**
 * Canonical display order for the usage dashboard. Which group (flow vs.
 * stock) each resource belongs to comes from `UsageResourceItem.kind` on
 * the API response, not a second hardcoded list here -- that list existed
 * once and had already drifted from the backend's own split by the time it
 * was caught in review.
 */
export const QUOTA_RESOURCE_ORDER: readonly QuotaResource[] = [
  QuotaResource.TEST_EXECUTIONS,
  QuotaResource.TRACING_SPANS,
  QuotaResource.TEST_GENERATION,
  QuotaResource.MODEL_TOKENS,
  QuotaResource.SEATS,
  QuotaResource.PROJECTS,
  QuotaResource.ENDPOINTS,
];

/**
 * Utilization at or above this fraction of `limit` puts a resource in the
 * `approaching` zone (see `utils/quota.ts:classifyZone`). One shared
 * constant -- it used to live separately in `QuotaBanner` and
 * `UsageOverviewTab` and was about to gain a third and fourth copy with the
 * brand-row badge and org-menu block.
 */
export const WARNING_THRESHOLD = 0.8;

/** The public pricing page: where every "Upgrade" affordance links, and every
 * "Learn about Enterprise" prompt on an EE feature's empty state. The page
 * publishes the same per-tier limits and capabilities this app enforces, so it
 * is the one place a reader who just hit a ceiling -- or found a feature
 * gated -- can see what a higher tier would give them.
 *
 * One constant rather than a URL per call site: this moved once already
 * (`/editions` -> `/pricing`, which still 301s) and the three EE empty states
 * had each hardcoded the old path, so the move had to be made in four places.
 * Link to the destination directly; an upgrade prompt is the wrong place to
 * spend a redirect. */
export const UPGRADE_URL = 'https://rhesis.ai/pricing';
