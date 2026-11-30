import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

/**
 * The result's trace and the project it sits in. A result scored from an existing trace
 * keeps that trace's own project, which can differ from the run's.
 */
export function traceOfResult(
  test: TestResultDetail,
  runProjectId?: string
): { traceId: string; projectId: string } | null {
  const scoredFrom = test.test_output?.trace_id;
  const traceId = test.trace_id ?? scoredFrom;
  const projectId =
    traceId && traceId === scoredFrom && test.test_output?.trace_project_id
      ? test.test_output.trace_project_id
      : (test.project_id ?? runProjectId);
  return traceId && projectId ? { traceId, projectId } : null;
}
