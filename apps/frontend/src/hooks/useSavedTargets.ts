'use client';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import * as React from 'react';
import { savedTargetKeys } from '@/constants/query-keys';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { readActiveProjectId } from '@/utils/active-project';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  SavedTarget,
  SavedTargetUsage,
  SpanTargetProposal,
} from '@/utils/api-client/interfaces/saved-target';

const NO_TARGETS: SavedTarget[] = [];

/** The active project, as the saved-target queries are keyed by it. */
export function useSavedTargetsProjectId(): string {
  const { activeProject } = useActiveProject();
  return activeProject?.id
    ? String(activeProject.id)
    : (readActiveProjectId() ?? '');
}

function client(projectId: string) {
  return new ApiClientFactory(
    undefined,
    projectId || undefined
  ).getSavedTargetsClient();
}

/** The active project's saved targets, by name. */
export function useSavedTargets(enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  const projectId = useSavedTargetsProjectId();
  const query = useQuery<SavedTarget[]>({
    queryKey: savedTargetKeys.all(projectId),
    queryFn: () => client(projectId).listSavedTargets(),
    enabled: enabled && isAuthenticated && !!projectId,
  });
  return { ...query, data: query.data ?? NO_TARGETS };
}

export function useSavedTarget(id: string | null) {
  const isAuthenticated = useIsAuthenticated();
  const projectId = useSavedTargetsProjectId();
  return useQuery<SavedTarget>({
    queryKey: savedTargetKeys.one(projectId, id ?? ''),
    queryFn: () => client(projectId).getSavedTarget(id ?? ''),
    enabled: isAuthenticated && !!id && !!projectId,
  });
}

/** The metrics that use a saved target. */
export function useSavedTargetUsages(id: string | null) {
  const isAuthenticated = useIsAuthenticated();
  const projectId = useSavedTargetsProjectId();
  return useQuery<SavedTargetUsage[]>({
    queryKey: savedTargetKeys.usages(projectId, id ?? ''),
    queryFn: () => client(projectId).getSavedTargetMetrics(id ?? ''),
    enabled: isAuthenticated && !!id && !!projectId,
  });
}

/** Forget the cached saved targets after a write. */
export function useRefreshSavedTargets() {
  const queryClient = useQueryClient();
  const projectId = useSavedTargetsProjectId();
  return React.useCallback(
    () =>
      queryClient.invalidateQueries({
        queryKey: savedTargetKeys.all(projectId),
      }),
    [queryClient, projectId]
  );
}

/** "Evaluate spans like this": the target proposed from one span, once asked. */
export function useSpanTargetProposal(spanDbId: string | null) {
  const isAuthenticated = useIsAuthenticated();
  const projectId = useSavedTargetsProjectId();
  return useQuery<SpanTargetProposal>({
    queryKey: savedTargetKeys.proposal(projectId, spanDbId ?? ''),
    queryFn: ({ signal }) =>
      client(projectId).proposeTargetFromSpan(spanDbId ?? '', signal),
    enabled: isAuthenticated && !!spanDbId,
  });
}
