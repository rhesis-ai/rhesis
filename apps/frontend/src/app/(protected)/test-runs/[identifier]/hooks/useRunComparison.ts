'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { useNotifications } from '@/components/common/NotificationContext';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { readActiveProjectId } from '@/utils/active-project';
import { testRunComparisonKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { RunComparison } from '@/utils/api-client/interfaces/test-run';

interface RunComparisonState {
  /** Undefined while loading, null when there is none (an unfinished run, or the request
   * failed), so the block renders its own empty state. */
  comparison: RunComparison | null | undefined;
  /** Stores the comparison, with what a model finds in the tests that now fail. */
  explain: () => void;
  explaining: boolean;
}

/** Rhesis's verdict on a run against a baseline. */
export function useRunComparison(
  testRunId: string,
  baselineId: string
): RunComparisonState {
  const queryClient = useQueryClient();
  const notifications = useNotifications();
  const announce = useAnnounce();
  const { activeProject } = useActiveProject();
  const projectId = activeProject?.id
    ? String(activeProject.id)
    : readActiveProjectId();
  const enabled = Boolean(projectId && testRunId && baselineId);

  const keyOf = (baseline: string) =>
    testRunComparisonKeys.detail(projectId ?? '', testRunId, baseline);
  const client = () =>
    new ApiClientFactory(undefined, projectId ?? undefined).getTestRunsClient();

  const { data, isError } = useQuery<RunComparison>({
    queryKey: keyOf(baselineId),
    queryFn: () => client().getComparison(testRunId, baselineId),
    enabled,
    retry: false,
  });

  const explanation = useMutation({
    // Named by its variable: another baseline may be picked before the answer arrives.
    mutationFn: (baseline: string) =>
      client().createComparison(testRunId, baseline),
    onSuccess: (stored, baseline) => {
      queryClient.setQueryData(keyOf(baseline), stored);
      announce('The model has looked at the differences.');
    },
    onError: () =>
      notifications.show('Failed to explain the difference', {
        severity: 'error',
      }),
  });

  return {
    comparison: !enabled || isError ? null : data,
    explain: () => explanation.mutate(baselineId),
    explaining: explanation.isPending && explanation.variables === baselineId,
  };
}
