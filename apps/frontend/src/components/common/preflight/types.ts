/** Shared shapes and labels for the preflight checks dialog. */

export type CheckStatus =
  | 'running'
  | 'passed'
  | 'failed'
  | 'warning'
  | 'skipped';

export interface CheckState {
  check_id: string;
  label: string;
  status: CheckStatus;
  message?: string;
  detail?: string;
  composite_key: string;
  test_set_id?: string;
  test_set_name?: string;
}

/** One group of per-test-set checks, one table row. */
export interface TestSetGroup {
  id: string;
  name: string;
  checks: CheckState[];
}

/** Shown as the secondary line while a check is still running. */
export const DEFAULT_DESCRIPTIONS: Record<string, string> = {
  test_set_not_empty: 'Checking the test set contains tests',
  endpoint_connectivity: 'Testing endpoint reachability',
  evaluation_model: 'Validating evaluation model configuration',
  execution_model: 'Validating execution model configuration',
  given_turns: 'Checking the endpoint can take earlier conversation',
  requirement_metric_coverage: 'Checking requirement-metric associations',
  metric_compatibility: 'Checking metric-endpoint compatibility',
  metric_functionality: 'Verifying metric implementations',
  judge_calls: 'Counting the judge calls the run makes',
};

/** Row order for the shared checks; anything unlisted is appended. */
export const SHARED_CHECK_ORDER = [
  'endpoint_connectivity',
  'evaluation_model',
  'execution_model',
  'given_turns',
];

/** Row order for a test set's checks; anything unlisted is appended. */
export const PER_TEST_SET_CHECK_ORDER = [
  'test_set_not_empty',
  'requirement_metric_coverage',
  'metric_compatibility',
  'metric_functionality',
  'judge_calls',
];

export function checkDescription(check: CheckState): string | undefined {
  return check.message || DEFAULT_DESCRIPTIONS[check.check_id] || undefined;
}

/** What the preflight run as a whole came to. */
export interface PreflightOutcome {
  kind: 'passed' | 'warning' | 'failed' | 'timeout';
  passed: number;
  failed: number;
  warnings: number;
}

/** The one line a test set's row shows for all of its checks. */
export interface GroupStatus {
  status: CheckStatus;
  text: string;
}

export function groupStatus(checks: CheckState[]): GroupStatus {
  const failed = checks.filter(c => c.status === 'failed');
  const warnings = checks.filter(c => c.status === 'warning');
  const running = checks.filter(c => c.status === 'running');

  if (failed.length > 0) {
    return {
      status: 'failed',
      text:
        failed.length === 1
          ? failed[0].label
          : `${failed.length} checks failed`,
    };
  }
  if (warnings.length > 0) {
    return {
      status: 'warning',
      text:
        warnings.length === 1
          ? warnings[0].label
          : `${warnings.length} warnings`,
    };
  }
  if (running.length > 0) {
    return {
      status: 'running',
      text: `${checks.length - running.length} of ${checks.length} checks`,
    };
  }
  return { status: 'passed', text: 'All checks passed' };
}
