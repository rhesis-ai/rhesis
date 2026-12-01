'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { testKeys, traceKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TraceToolCalls } from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';

const TRACE_TOOL_CALLS_STALE_MS = 60_000;

/** A trace's tool calls as expected tool calls; fetched only while `enabled`. */
export function useTraceToolCalls(
  traceId: string,
  projectId: string,
  enabled: boolean
) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<TraceToolCalls>({
    queryKey: traceKeys.toolCalls(traceId, projectId),
    queryFn: () =>
      new ApiClientFactory()
        .getTelemetryClient()
        .getTraceToolCalls(traceId, projectId),
    enabled: enabled && Boolean(traceId && projectId) && isAuthenticated,
    // A stored trace's calls don't change; the copy button and its dialog share one read.
    staleTime: TRACE_TOOL_CALLS_STALE_MS,
  });
}

/**
 * The test whose expectation is being replaced; fetched only while `enabled`. Always read
 * fresh: its whole configuration is saved back, so a cached copy would undo other edits.
 */
export function useTestDetail(testId: string, enabled: boolean) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<TestDetail>({
    queryKey: testKeys.detail(testId),
    queryFn: () => new ApiClientFactory().getTestsClient().getTest(testId),
    enabled: enabled && Boolean(testId) && isAuthenticated,
    staleTime: 0,
    refetchOnMount: 'always',
  });
}

/** Saves a test's whole `test_configuration`, then refreshes the test. */
export function useSaveTestConfiguration(testId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (testConfiguration: Record<string, unknown>) =>
      new ApiClientFactory()
        .getTestsClient()
        .updateTest(testId, { test_configuration: testConfiguration }),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: testKeys.detail(testId) }),
  });
}
