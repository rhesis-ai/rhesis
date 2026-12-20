'use client';

import { keepPreviousData, useMutation, useQuery } from '@tanstack/react-query';
import { jobKeys, traceKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { Job } from '@/utils/api-client/interfaces/job';
import type {
  TraceRescoreRequest,
  TraceRescoreResponse,
} from '@/utils/api-client/interfaces/trace-rescore';

/** How often a running re-score's progress is read. */
const RESCORE_POLL_MS = 3000;

/** What a re-score would cover, from its dry run; fetched only while `enabled`. */
export function useRescorePreview(
  request: TraceRescoreRequest,
  enabled: boolean
) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<TraceRescoreResponse>({
    queryKey: traceKeys.rescorePreview(request),
    queryFn: () =>
      new ApiClientFactory()
        .getTelemetryClient()
        .rescoreTraces({ ...request, dry_run: true }),
    enabled: enabled && Boolean(request.project_id) && isAuthenticated,
    staleTime: 0,
    retry: false,
    // Changing the chosen metrics re-asks the dry run; the counts stay on screen
    // meanwhile rather than collapsing back to a spinner.
    placeholderData: keepPreviousData,
  });
}

/** Queues the re-score. */
export function useStartRescore() {
  return useMutation({
    mutationFn: (request: TraceRescoreRequest) =>
      new ApiClientFactory()
        .getTelemetryClient()
        .rescoreTraces({ ...request, dry_run: false }),
  });
}

/** Asks the worker to stop a running re-score. */
export function useStopRescore() {
  return useMutation({
    mutationFn: (jobId: string) =>
      new ApiClientFactory().getJobsClient().cancelJob(jobId),
  });
}

/** The re-score job, read until it stops. */
export function useRescoreJob(jobId: string | null) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<Job>({
    queryKey: jobKeys.detail(jobId ?? ''),
    queryFn: () => new ApiClientFactory().getJobsClient().getJob(jobId ?? ''),
    enabled: Boolean(jobId) && isAuthenticated,
    refetchInterval: query =>
      query.state.data?.is_terminal ? false : RESCORE_POLL_MS,
  });
}
