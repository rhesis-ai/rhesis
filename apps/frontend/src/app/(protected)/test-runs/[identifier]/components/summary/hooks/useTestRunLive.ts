'use client';

import { useState, useEffect, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useWebSocketContext } from '@/contexts/WebSocketContext';
import { EventType } from '@/utils/websocket/types';
import type { VerdictMatrix } from '@/utils/api-client/interfaces/test-run';
import { useAccessibilityMode } from '@/hooks/useAccessibilityMode';

const LIVE_POLL_MS = 3000;
/**
 * With the socket up its ticks say when to read; this only covers a lost one.
 *
 * Without it a dropped subscription froze the grid for the whole run: no
 * ticks arrived and nothing else asked the server. Same backstop the run's
 * status query keeps (useLiveTestRun).
 */
const LIVE_SAFETY_POLL_MS = 20_000;

const verdictMatrixKey = (testRunId: string) => [
  'test-runs',
  'verdict-matrix',
  testRunId,
];

export function useTestRunLive(
  testRunId: string,
  initialMatrix?: VerdictMatrix
): {
  matrix: VerdictMatrix | undefined;
  isLoading: boolean;
  isTerminal: boolean;
  isConnected: boolean;
} {
  const queryClient = useQueryClient();
  const { isConnected, subscribe, subscribeToChannel, unsubscribeFromChannel } =
    useWebSocketContext();
  // Accessibility mode: no polling or pushed updates; the header's Refresh
  // button reloads instead (WCAG 2.2.2).
  const manualOnly = useAccessibilityMode();

  const [subscriptionFailed, setSubscriptionFailed] = useState(false);
  useEffect(() => setSubscriptionFailed(false), [testRunId]);

  const liveUpdates = isConnected && !subscriptionFailed;
  const channel = `test_run:${testRunId}`;

  // After the first full fetch (with test_ids), subsequent refetches use
  // ?columns=none to skip the test_ids array (client already has them). A
  // server-prefetched initialMatrix already carries test_ids, so it counts
  // as that first fetch. Reset per testRunId -- but only on an actual
  // change, not the mount that seeds it -- so switching runs without a
  // remount still fetches the new run's test_ids on its first request.
  const hasFetched = useRef(Boolean(initialMatrix));
  const seededRunIdRef = useRef(initialMatrix ? testRunId : null);
  useEffect(() => {
    if (seededRunIdRef.current === testRunId) return;
    hasFetched.current = false;
    seededRunIdRef.current = testRunId;
  }, [testRunId]);

  const { data: matrix, isLoading } = useQuery<VerdictMatrix>({
    queryKey: verdictMatrixKey(testRunId),
    queryFn: async () => {
      const client = new ApiClientFactory().getTestRunsClient();
      const columns = hasFetched.current ? 'none' : undefined;
      const result = await client.getVerdictMatrix(testRunId, columns);
      hasFetched.current = true;
      // A columns=none response omits test_ids entirely (the server didn't
      // resend it, not that the run has none) -- carry the array already in
      // cache forward. It's fixed for the run's lifetime, so this can never
      // go stale, and without it every consumer downstream of test_ids would
      // silently see zero tests on every refetch after the first.
      if (result.test_ids === null) {
        const previous = queryClient.getQueryData<VerdictMatrix>(
          verdictMatrixKey(testRunId)
        );
        if (previous?.test_ids) {
          result.test_ids = previous.test_ids;
        }
      }
      return result;
    },
    initialData: initialMatrix,
    // The server just fetched this -- trust it at mount instead of
    // immediately re-requesting the same data; refetchInterval is what
    // keeps it fresh from here.
    refetchOnMount: false,
    refetchInterval: query => {
      if (manualOnly) return false;
      if (query.state.data?.is_terminal) return false;
      return liveUpdates ? LIVE_SAFETY_POLL_MS : LIVE_POLL_MS;
    },
  });

  // Subscribe to the channel once we have the project_id.
  useEffect(() => {
    if (manualOnly || !matrix?.project_id || !isConnected) return;
    subscribeToChannel(channel, matrix.project_id);
    return () => {
      unsubscribeFromChannel(channel);
    };
  }, [
    manualOnly,
    matrix?.project_id,
    isConnected,
    channel,
    subscribeToChannel,
    unsubscribeFromChannel,
  ]);

  // Handle WebSocket events.
  useEffect(() => {
    if (manualOnly) return;
    const forThisRun =
      (handler: () => void) =>
      (msg: { channel?: string | null }): void => {
        if (msg.channel === channel) handler();
      };

    const unsubProgress = subscribe(
      EventType.TEST_RUN_PROGRESSED,
      forThisRun(() =>
        queryClient.invalidateQueries({
          queryKey: verdictMatrixKey(testRunId),
        })
      )
    );
    const unsubError = subscribe(
      EventType.SUBSCRIPTION_ERROR,
      forThisRun(() => setSubscriptionFailed(true))
    );
    return () => {
      unsubProgress();
      unsubError();
    };
  }, [manualOnly, testRunId, channel, subscribe, queryClient]);

  // On reconnect, re-fetch immediately.
  const prevConnected = useRef(isConnected);
  useEffect(() => {
    if (!manualOnly && isConnected && !prevConnected.current) {
      void queryClient.invalidateQueries({
        queryKey: verdictMatrixKey(testRunId),
      });
    }
    prevConnected.current = isConnected;
  }, [manualOnly, isConnected, testRunId, queryClient]);

  return {
    matrix,
    isLoading,
    isTerminal: matrix?.is_terminal ?? false,
    isConnected,
  };
}
