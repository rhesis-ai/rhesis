'use client';

import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { testKeys, traceKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  ExpectedToolCall,
  TraceToolCalls,
} from '@/utils/api-client/interfaces/expected-tool-calls';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';

const TRACE_TOOL_CALLS_STALE_MS = 60_000;

const toolCallsQuery = (traceId: string, projectId: string) => ({
  queryKey: traceKeys.toolCalls(traceId, projectId),
  queryFn: () =>
    new ApiClientFactory()
      .getTelemetryClient()
      .getTraceToolCalls(traceId, projectId),
  // A stored trace's calls don't change; the copy button and its dialog share one read.
  staleTime: TRACE_TOOL_CALLS_STALE_MS,
});

/** A trace's tool calls as expected tool calls; fetched only while `enabled`. */
export function useTraceToolCalls(
  traceId: string,
  projectId: string,
  enabled: boolean
) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<TraceToolCalls>({
    ...toolCallsQuery(traceId, projectId),
    enabled: enabled && Boolean(traceId && projectId) && isAuthenticated,
  });
}

/** Each trial's tool calls, or null until all are known: one missing would make "every trial" a guess. */
export function useTrialsToolCalls(
  traces: Array<{ traceId: string; projectId: string } | null>,
  enabled: boolean
): ExpectedToolCall[][] | null {
  const isAuthenticated = useIsAuthenticated();
  const known = traces.filter(trace => trace !== null);
  const complete = known.length === traces.length;
  const results = useQueries({
    queries: known.map(({ traceId, projectId }) => ({
      ...toolCallsQuery(traceId, projectId),
      enabled: enabled && complete && isAuthenticated,
    })),
  });
  const calls = results.flatMap(({ data }) => (data ? [data.tool_calls] : []));
  return complete && calls.length === traces.length ? calls : null;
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
