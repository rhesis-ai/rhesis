/** The session page: what a coding agent did for one request. */

export const SESSIONS_PATH = '/sessions';

export const sessionHref = (id: string) => `${SESSIONS_PATH}/${id}`;

/** Query parameters in the links a coding agent sends. */
export const SESSION_PARAM = {
  RUN: 'run',
  COMPARISON: 'comparison',
  /** Opens the Plan tab with the approval card in view. */
  APPROVE: 'approve',
} as const;

/** Mirrors the backend `ApprovalState`. */
export const APPROVAL_STATE = {
  APPROVED: 'approved',
  NEEDED: 'needed',
  NO_BUDGET: 'no_budget',
} as const;

/** The backend error code for an approval of a plan or budget that changed meanwhile. */
export const APPROVAL_STALE = 'approval_stale';

/** Mirrors the backend `DevSessionStatus`. */
export const SESSION_STATUS = {
  ACTIVE: 'active',
  KEPT: 'kept',
  DISCARDED: 'discarded',
} as const;

export const SESSION_STATUS_LABEL: Record<string, string> = {
  [SESSION_STATUS.ACTIVE]: 'In progress',
  [SESSION_STATUS.KEPT]: 'Kept',
  [SESSION_STATUS.DISCARDED]: 'Discarded',
};

export const SESSION_STATUS_COLOR: Record<
  string,
  'default' | 'info' | 'success'
> = {
  [SESSION_STATUS.ACTIVE]: 'info',
  [SESSION_STATUS.KEPT]: 'success',
  [SESSION_STATUS.DISCARDED]: 'default',
};

/** Mirrors the backend `ApprovalMode`. */
export const APPROVAL_MODE = {
  PLAN: 'plan',
  EACH_CREATE: 'each_create',
  EACH_RUN: 'each_run',
} as const;
export type ApprovalMode = (typeof APPROVAL_MODE)[keyof typeof APPROVAL_MODE];

export const APPROVAL_MODE_LABEL: Record<string, string> = {
  [APPROVAL_MODE.PLAN]: 'Once, for the plan and budget',
  [APPROVAL_MODE.EACH_CREATE]: 'Before each thing it creates',
  [APPROVAL_MODE.EACH_RUN]: 'Before each run',
};

/** Mirrors the backend `ComparisonVerdict`. */
export const COMPARISON_VERDICT = {
  BETTER: 'better',
  WORSE: 'worse',
  NOT_DISTINGUISHABLE: 'not_distinguishable',
  TOO_FEW_TESTS: 'too_few_tests',
} as const;

export const COMPARISON_VERDICT_LABEL: Record<string, string> = {
  [COMPARISON_VERDICT.BETTER]: 'Better',
  [COMPARISON_VERDICT.WORSE]: 'Worse',
  [COMPARISON_VERDICT.NOT_DISTINGUISHABLE]: "Can't tell",
  [COMPARISON_VERDICT.TOO_FEW_TESTS]: 'Too few conversations',
};

export const COMPARISON_VERDICT_COLOR: Record<
  string,
  'default' | 'success' | 'error' | 'warning'
> = {
  [COMPARISON_VERDICT.BETTER]: 'success',
  [COMPARISON_VERDICT.WORSE]: 'error',
  [COMPARISON_VERDICT.NOT_DISTINGUISHABLE]: 'default',
  [COMPARISON_VERDICT.TOO_FEW_TESTS]: 'warning',
};

/** Mirrors the backend `BaselineKind`. */
export const BASELINE_KIND_LABEL: Record<string, string> = {
  merged: 'the last run on merged code',
  previous: 'the run before the change',
  explicit: 'the run it was asked to compare with',
};

/** Mirrors the backend `RunOrigin`. */
export const RUN_ORIGIN_LABEL: Record<string, string> = {
  local: 'On your machine',
  ci: 'In CI',
  platform: 'On the platform',
};

export const RUN_LIVE_STATUSES = new Set(['queued', 'progress', 'running']);

/** While a run is going, the page reads the session again this often. */
export const SESSION_REFETCH_MS = 5_000;

export const SESSION_TAB = {
  PLAN: 'plan',
  RUNS: 'runs',
  FAILURES: 'failures',
  COMPARISONS: 'comparisons',
  CHANGES: 'changes',
  ITEMS: 'items',
} as const;
export type SessionTab = (typeof SESSION_TAB)[keyof typeof SESSION_TAB];

/** The tabs in display order; the ones with a count show it in parentheses. */
export const SESSION_TABS: readonly {
  key: SessionTab;
  label: string;
  counted: boolean;
}[] = [
  { key: SESSION_TAB.PLAN, label: 'Plan', counted: false },
  { key: SESSION_TAB.RUNS, label: 'Runs', counted: true },
  { key: SESSION_TAB.FAILURES, label: 'What went wrong', counted: true },
  { key: SESSION_TAB.COMPARISONS, label: 'Did it help', counted: true },
  { key: SESSION_TAB.CHANGES, label: 'Code changes', counted: true },
  { key: SESSION_TAB.ITEMS, label: 'What it made', counted: true },
];

/** Plain names for what a session made or used. Keys are backend entity types. */
export const SESSION_ITEM_LABEL: Record<string, string> = {
  Requirement: 'Requirements',
  Metric: 'Checks',
  TestSet: 'Sets of conversations',
  Test: 'Conversations',
  TestRun: 'Runs',
  SavedTarget: 'Saved targets',
  Tag: 'Tags',
  Endpoint: 'Connected agent functions',
};

/** Where each item type's page is, by backend entity type. */
export const SESSION_ITEM_PATH: Record<string, string> = {
  Requirement: '/requirements',
  Metric: '/metrics',
  TestSet: '/test-sets',
  TestRun: '/test-runs',
  SavedTarget: '/metrics/targets',
  Endpoint: '/endpoints',
};

/** Mirrors the backend `SessionItemRole`. */
export const SESSION_ITEM_ROLE = { CREATED: 'created', USED: 'used' } as const;
