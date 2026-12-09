import type { WithPermittedActions } from '@/types/affordances';

/** A coding agent's session, as `GET /dev_sessions` lists it. */
export interface DevSession extends WithPermittedActions {
  id: string;
  user_id: string;
  project_id: string;
  title: string;
  status: string;
  approval_mode: string;
  budget_usd: number | null;
  created_at: string;
  ended_at: string | null;
}

export interface NamedRef {
  id: string;
  name: string;
}

export interface SessionPlan {
  summary: string | null;
  flows: { name: string; risk: string; why?: string | null }[];
  probes: { name: string; reads?: string | null }[];
  first_check: { conversations: number; estimate_usd?: number | null } | null;
  requirements: NamedRef[];
  metrics: NamedRef[];
  test_sets: NamedRef[];
}

export interface RunCode {
  sha?: string;
  dirty?: string[];
  /** Present when there are more dirty files than `dirty` lists. */
  dirty_count?: number;
  surface?: string;
}

export interface FailureSample {
  test?: string;
  repeat: number;
  trace_id?: string;
  span_id?: string;
}

/** A failure group, as `list_failure_groups` returns it. */
export interface FailureGroup {
  key: string;
  count: number;
  tests: number;
  metric?: string;
  kind?: string;
  on?: string;
  error?: string;
  what?: string;
  where?: string;
  samples?: FailureSample[];
}

export interface RunWarning {
  code: string;
  count: number;
  fix: string;
  probe?: string;
  error?: string;
}

/** One run on the session page: `get_run_summary`'s shape plus its failure groups. */
export interface SessionRun {
  created_at: string;
  test_set: NamedRef | null;
  run: {
    id: string;
    status: string;
    origin?: string;
    code?: RunCode;
    tests?: number;
    repeats?: number;
    minutes?: number;
    cost_usd?: number;
    done?: number;
    of?: number;
  };
  /** Present once the run has finished. */
  verdict?: string;
  metrics?: { name: string; passed: number; of: number }[];
  effects?: { probe: string; tests_changed: number; keys_changed: number }[];
  errors?: number;
  not_judged?: number;
  warnings?: RunWarning[];
  failures?: FailureGroup[];
  failure_groups?: number;
  /** Conversations that ran but that no check judged, with why. */
  not_judged_samples?: {
    count: number;
    samples: (FailureSample & { reason?: string | null })[];
  };
  url: string;
}

export interface ComparedMetric {
  name: string;
  before: number;
  after: number;
  delta: number;
  noise: number;
  p: number;
  verdict: string;
  tests?: number;
}

export interface FlippedTest {
  test: string;
  before: string;
  after: string;
  trace_id?: string;
  span_id?: string;
}

/** What `compare_runs` returned, stored with the comparison. */
export interface ComparisonResult {
  verdict: string;
  method?: string;
  runs_needed?: string;
  tests_matched?: number;
  tests_only_in_one?: number;
  metrics: ComparedMetric[];
  effects?: { metric: string; failing_before: number; failing_after: number }[];
  flipped?: {
    to_fail?: FlippedTest[];
    more_to_fail?: number;
    to_pass?: number;
    to_pass_tests?: string[];
  };
  surface?: Record<string, string>;
  cost_usd_per_conversation?: {
    before: number;
    after: number;
    verdict: string;
  };
  /** Reported with no verdict: a busy machine slows every test at once. */
  seconds_per_conversation?: { before: number; after: number };
}

export interface SessionComparison {
  id: string;
  created_at: string;
  test_run_id: string;
  baseline_run_id: string;
  baseline_kind: string;
  verdict: string;
  result: ComparisonResult;
}

export interface SessionChange {
  at: string;
  files: string[];
  summary: string | null;
  sha: string | null;
  commit_url: string | null;
}

export interface SessionItemGroup {
  role: string;
  entity_type: string;
  count: number;
  entries: NamedRef[];
}

/** `GET /dev_sessions/{id}/page`: everything one session did. */
export interface DevSessionPage extends DevSession {
  request: string;
  project: NamedRef;
  repo: { name: string; key: string | null; web_url: string | null };
  spent_usd: number;
  budget_stop: { needed_usd: number; left_usd: number; at: string } | null;
  /** Only a person signed in to the app can approve: `can_approve` says this viewer may. */
  approval?: {
    state: string;
    budget_usd: number | null;
    approved_budget_usd: number | null;
    approved_at: string | null;
    can_approve: boolean;
  } | null;
  read: {
    files: { path: string; why: string | null }[];
    summary: string | null;
  } | null;
  plan: SessionPlan | null;
  runs: SessionRun[];
  comparisons: SessionComparison[];
  changes: SessionChange[];
  notes: { at: string; text: string }[];
  items: SessionItemGroup[];
}
