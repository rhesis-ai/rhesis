import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { sentMessageCount } from '@/utils/test-output';

export function formatDuration(ms: number): string {
  const mins = Math.floor(ms / 60000);
  const secs = Math.floor((ms % 60000) / 1000);
  return `${mins}m ${secs}s`;
}

export function getRunExpectedTestCount(testRun: TestRunDetail): number | null {
  const fromRun = testRun.attributes?.total_tests;
  if (typeof fromRun === 'number' && fromRun > 0) return fromRun;

  const fromTestSet = testRun.test_set?.attributes?.metadata?.total_tests;
  if (typeof fromTestSet === 'number' && fromTestSet > 0) return fromTestSet;

  return null;
}

/** The user messages sent to the endpoint; history doesn't count. */
export function resolveTurnCount(result: TestResultDetail): number {
  return sentMessageCount(result.test_output) || 1;
}

export function formatAvgTurnSubtitle(avg: number | null): string {
  if (avg === null) return '';
  const rounded = Math.round(avg);
  const label = rounded === 1 ? 'message' : 'messages';
  return `Avg. ${rounded} ${label}`;
}
