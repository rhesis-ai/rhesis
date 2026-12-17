'use client';

import { useQuery } from '@tanstack/react-query';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { readActiveProjectId } from '@/utils/active-project';
import { testRunComparisonKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { RunComparison } from '@/utils/api-client/interfaces/test-run';

/**
 * Rhesis's verdict on a run against a baseline. Undefined while loading, null when there is
 * none (an unfinished run, or the request failed), so the block renders its own empty state.
 */
export function useRunComparison(
  testRunId: string,
  baselineId: string
): RunComparison | null | undefined {
  const { activeProject } = useActiveProject();
  const projectId = activeProject?.id
    ? String(activeProject.id)
    : readActiveProjectId();
  const enabled = Boolean(projectId && testRunId && baselineId);

  const { data, isError } = useQuery<RunComparison>({
    queryKey: testRunComparisonKeys.detail(
      projectId ?? '',
      testRunId,
      baselineId
    ),
    queryFn: () =>
      new ApiClientFactory(undefined, projectId ?? undefined)
        .getTestRunsClient()
        .getComparison(testRunId, baselineId),
    enabled,
    retry: false,
  });

  if (!enabled || isError) return null;
  return data;
}
