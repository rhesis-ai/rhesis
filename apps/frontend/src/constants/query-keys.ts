function createEntityKeys<T extends string>(root: T) {
  return {
    all: () => [root] as const,
    list: (filter = '', page = 0, pageSize = 25, sortBy = '', sortOrder = '') =>
      [root, 'list', filter, page, pageSize, sortBy, sortOrder] as const,
    detail: (id: string) => [root, 'detail', id] as const,
  };
}

export const testKeys = {
  ...createEntityKeys('tests'),
  /** Distinct filter values, optionally narrowed to one test set. */
  facets: (testSetId?: string) =>
    ['tests', 'facets', testSetId ?? null] as const,
};
export const testSetKeys = createEntityKeys('test-sets');
export const testRunKeys = createEntityKeys('test-runs');
// Groups of runs started together, keyed by the runs' shared batch id.
export const testRunBatchKeys = {
  all: () => ['test-run-batches'] as const,
  detail: (batchId: string) => ['test-run-batches', 'detail', batchId] as const,
  /** One run's verdict grid, as the batch page's progress strips read it. */
  runMatrix: (runId: string) =>
    ['test-run-batches', 'run-matrix', runId] as const,
  /** Groups of the same tag or schedule started before ``before``. */
  earlier: (
    testSetTag: string | null,
    scheduleId: string | null,
    before: string,
    testSetIds: string[] | null
  ) =>
    [
      'test-run-batches',
      'earlier',
      testSetTag,
      scheduleId,
      before,
      testSetIds,
    ] as const,
};
export const scheduleKeys = {
  ...createEntityKeys('test-run-schedules'),
  /** Calendar window: every active schedule's runs between two instants. */
  occurrences: (from: string, to: string) =>
    ['test-run-schedules', 'occurrences', from, to] as const,
  /** The plain-words summary and next runs for a spec being edited. */
  preview: (spec: string) => ['test-run-schedules', 'preview', spec] as const,
  forTestSet: (testSetId: string) =>
    ['test-run-schedules', 'test-set', testSetId] as const,
};
export const endpointKeys = {
  ...createEntityKeys('endpoints'),
  // Under the 'endpoints' root so invalidating endpoint queries refreshes it too.
  setupStatus: (userScope: string, projectId: string) =>
    ['endpoints', 'setup-status', userScope, projectId] as const,
  report: (id: string, days: number) =>
    ['endpoints', 'report', id, days] as const,
};
export const metricKeys = createEntityKeys('metrics');
export const sourceKeys = createEntityKeys('sources');
export const taskKeys = createEntityKeys('tasks');
/** Coding agent sessions and their pages. */
export const jobKeys = {
  ...createEntityKeys('jobs'),
  /** A job's log entries, keyed by cursor so a poll does not clobber earlier pages. */
  activity: (id: string, afterSequence?: number) =>
    ['jobs', 'activity', id, afterSequence ?? null] as const,
};
export const experimentKeys = createEntityKeys('experiments');
export const modelKeys = createEntityKeys('models');
export const requirementKeys = createEntityKeys('requirements');
export const projectKeys = createEntityKeys('projects');
export const explorerKeys = createEntityKeys('explorer');

export const annotationKeys = {
  ...createEntityKeys('annotations'),
  /** Every annotation on one parent. */
  entity: (entityType: string, entityId: string) =>
    ['annotations', 'entity', entityType, entityId] as const,
  /** Every annotation across one test run, results and traces alike. */
  testRun: (testRunId: string) =>
    ['annotations', 'test-run', testRunId] as const,
};

export const commentKeys = {
  list: (entityType: string, entityId: string) =>
    ['comments', entityType, entityId] as const,
};

export const topicKeys = {
  list: (entityType = '') => ['topics', 'list', entityType] as const,
};

export const categoryKeys = {
  list: (entityType = '') => ['categories', 'list', entityType] as const,
};

export const statusKeys = {
  list: (entityType = '') => ['statuses', 'list', entityType] as const,
};

export const tagKeys = {
  list: (entityType = '') => ['tags', 'list', entityType] as const,
};

export const userKeys = {
  list: (filter = '') => ['users', 'list', filter] as const,
};

export const typeLookupKeys = {
  list: (filter = '') => ['type-lookups', 'list', filter] as const,
};

export const traceKeys = {
  /** A trace's tool calls, read as a test's expected tool calls. */
  toolCalls: (traceId: string, projectId: string) =>
    ['traces', 'tool-calls', traceId, projectId] as const,
  /** The totals above the traces table, for one scope. */
  metrics: (
    projectId: string,
    testRunId: string,
    environment: string,
    range: string
  ) => ['traces', 'metrics', projectId, testRunId, environment, range] as const,
  /** What a re-score with these filters would cover (its dry run). */
  rescorePreview: (request: object) =>
    ['traces', 'rescore-preview', request] as const,
};

export const fileKeys = {
  all: ['files'] as const,
  list: (entityType: string, entityId: string) =>
    ['files', 'list', entityType, entityId] as const,
  metadata: (fileId: string) => ['files', 'metadata', fileId] as const,
  thumbnail: (fileId: string, size: number) =>
    ['files', 'thumbnail', fileId, size] as const,
  contentUrl: (fileId: string) => ['files', 'contentUrl', fileId] as const,
};

// Other keys that do not fit the pattern above: they are single fetches for a single value.
// These are scoped by a stable per-user identifier so cached auth data never bleeds
// across login/logout or user switches while the QueryClient is alive.

export const featureKeys = {
  all: (userScope: string) => ['features', userScope] as const,
};

export const usageKeys = {
  all: (userScope: string) => ['usage', userScope] as const,
  history: (userScope: string, months: number) =>
    ['usage', userScope, 'history', months] as const,
  forPeriod: (userScope: string, periodStart: string) =>
    ['usage', userScope, 'period', periodStart] as const,
};

export const permissionKeys = {
  all: (userScope: string, projectId: string) =>
    ['permissions', userScope, projectId] as const,
};

export const userSettingsKeys = {
  all: (userScope: string) => ['user-settings', userScope] as const,
};

export const onboardingStatusKeys = {
  all: (userScope: string) => ['onboarding-status', userScope] as const,
};

export const architectSessionKeys = {
  list: (userScope: string, projectId: string) =>
    ['architect-sessions', userScope, projectId] as const,
};

export const insightsTestRunIdsKeys = {
  all: () => ['insights-test-run-ids'] as const,
  scope: (filters: {
    endpointId: string;
    runFilterMode: string;
    timeRange: string;
    testRunIds: readonly string[];
    testSetIds?: readonly string[];
  }) => [...insightsTestRunIdsKeys.all(), filters] as const,
};

export const insightsSpanKeys = {
  all: () => ['insights-by-span'] as const,
  scope: (scope: {
    endpointId: string;
    timeRange: string;
    testRunIds: readonly string[];
    testSetIds?: readonly string[];
    environments?: readonly string[];
    source: string;
    groupBy: string;
  }) => [...insightsSpanKeys.all(), scope] as const,
};

type RunScope = {
  endpointId: string;
  timeRange: string;
  testRunIds: readonly string[];
  testSetIds: readonly string[];
  runFilterMode: string;
  includeExperiments: boolean;
  runTags: readonly string[];
};

type ResultScope = RunScope & {
  requirementIds: readonly string[] | null;
  impactIds: readonly string[] | null;
  statusIds: readonly string[] | null;
};

// Environment and requirement grouping changes do not affect test result charts.
function runScope(filters: RunScope): RunScope {
  return {
    endpointId: filters.endpointId,
    timeRange: filters.timeRange,
    testRunIds: filters.testRunIds,
    testSetIds: filters.testSetIds,
    runFilterMode: filters.runFilterMode,
    includeExperiments: filters.includeExperiments,
    runTags: filters.runTags,
  };
}

function resultScope(filters: ResultScope): ResultScope {
  return {
    ...runScope(filters),
    requirementIds: filters.requirementIds,
    impactIds: filters.impactIds,
    statusIds: filters.statusIds,
  };
}

export const insightsTrendKeys = {
  scope: (filters: ResultScope, grain: string) =>
    ['insights-trend', resultScope(filters), grain] as const,
};

export const insightsBreakdownKeys = {
  scope: (filters: ResultScope, dimension: string) =>
    ['insights-breakdown', resultScope(filters), dimension] as const,
};

export const insightsTestRunKeys = {
  scope: (filters: RunScope) =>
    ['insights-test-runs', runScope(filters)] as const,
};

export const insightsTraceKeys = {
  environments: (projectId?: string) =>
    ['insights-traces', projectId, 'environments'] as const,
  byDay: (
    projectId: string | undefined,
    range: string,
    environments: string[]
  ) => ['insights-traces', projectId, 'day', range, environments] as const,
};

export const insightsFailedTestIdsKeys = {
  all: () => ['insights-failed-test-ids'] as const,
  scope: (filters: {
    endpointId: string;
    runFilterMode: string;
    timeRange: string;
    testRunIds: readonly string[];
    testSetIds?: readonly string[];
    requirementId?: string;
    metricName?: string;
    topicName?: string;
    outcome?: string;
  }) => [...insightsFailedTestIdsKeys.all(), filters] as const,
};

// Deployment-wide (not user-scoped): status of the Rhesis platform API key on
// a local/self-hosted deployment. A single value shared across the app.
export const platformKeyKeys = {
  all: () => ['platform-rhesis-key'] as const,
};

/** The current user's signed-in apps (OAuth grants). */
export const oauthGrantKeys = {
  all: () => ['oauth-grants'] as const,
};

// Token and cost totals for one test run's traces, scoped by project because
// the metrics endpoint is.
export const testRunComparisonKeys = {
  detail: (projectId: string, testRunId: string, baselineId: string) =>
    ['test-run-comparison', projectId, testRunId, baselineId] as const,
};

export const testRunUsageKeys = {
  all: () => ['test-run-usage'] as const,
  detail: (projectId: string, testRunId: string) =>
    ['test-run-usage', projectId, testRunId] as const,
};

// Deployment-wide: exchange rates for showing costs in another currency. Not
// user-scoped -- they are published central-bank figures, the same for everyone.
export const exchangeRateKeys = {
  all: () => ['exchange-rates'] as const,
};

// Deployment-wide: which tool providers this build supports, what each one
// needs, and which auth methods the install can actually offer. The same for
// every user, and it only changes on release.
export const toolProviderKeys = {
  all: () => ['tool-providers'] as const,
};

// Deployment-wide: the metric target registry (what a metric can judge). The
// same for every user, and it only changes on release.
export const metricTargetKeys = {
  all: () => ['metric-targets'] as const,
  /** A draft target tried on a project's latest traces. */
  preview: (projectId: string, target: string) =>
    ['metric-targets', 'preview', projectId, target] as const,
  /** The cost of judging a draft target with a metric. */
  estimate: (projectId: string, targetAndMetric: string) =>
    ['metric-targets', 'estimate', projectId, targetAndMetric] as const,
  /** Which of a project's endpoints give a draft target spans. */
  availability: (projectId: string, target: string) =>
    ['metric-targets', 'availability', projectId, target] as const,
  /** One target in words. No project: the words come from the target alone. */
  words: (target: string) => ['metric-targets', 'words', target] as const,
};

// Per project: the saved targets metrics can follow, and what each is used by.
export const savedTargetKeys = {
  all: (projectId: string) => ['saved-targets', projectId] as const,
  one: (projectId: string, id: string) =>
    ['saved-targets', projectId, 'one', id] as const,
  usages: (projectId: string, id: string) =>
    ['saved-targets', projectId, 'usages', id] as const,
  /** A target proposed from one span ("Evaluate spans like this"). */
  proposal: (projectId: string, spanDbId: string) =>
    ['saved-targets', projectId, 'proposal', spanDbId] as const,
  /** The metrics "Add to a metric" offers. */
  metricChoices: (projectId: string, on: string, search: string) =>
    ['saved-targets', projectId, 'metric-choices', on, search] as const,
};

// Per project: the attribute keys recent spans carry, for target conditions.
export const spanAttributeKeys = {
  catalogue: (projectId: string) =>
    ['span-attributes', 'catalogue', projectId] as const,
};

/** The organization's settings as `GET /organizations/settings` returns them. */
export const organizationSettingsKeys = {
  all: () => ['organization-settings'] as const,
};
