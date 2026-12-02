'use client';

import { useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { testRunKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { isTerminalRunStatus, type RunStatus } from '@/constants/test-runs';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { useAccessibilityMode } from '@/hooks/useAccessibilityMode';
import { useWebSocketContext } from '@/contexts/WebSocketContext';
import { EventType, type WebSocketMessage } from '@/utils/websocket/types';

const POLL_MS = 3000;
/** With the socket up, ticks say when to read; this only covers a lost one. */
const LIVE_SAFETY_POLL_MS = 30_000;

/** Whether a progress tick means the status shown is about to change. */
function statusMayHaveMoved(
  status: string,
  payload: WebSocketMessage['payload']
): boolean {
  const inProgress: RunStatus = 'progress';
  if (status !== inProgress) return true; // queued, now running
  const completed = Number(payload?.completed ?? 0);
  const total = Number(payload?.total ?? 0);
  return total > 0 && completed >= total;
}

/**
 * Keeps testRun fresh while a run is in progress. The initial render is
 * server-fetched (page.tsx) as a one-shot snapshot that never updates on
 * its own. With the socket up the run's progress ticks say when to read it
 * again: when it starts and when its last test is in, the final tick being
 * sent after the terminal status is committed. Without the socket it polls.
 */
export function useLiveTestRun(
  testRunId: string,
  initialTestRun: TestRunDetail
): TestRunDetail {
  const accessibilityMode = useAccessibilityMode();
  const queryClient = useQueryClient();
  const { isConnected, subscribe, subscribeToChannel, unsubscribeFromChannel } =
    useWebSocketContext();
  const { data } = useQuery<TestRunDetail>({
    queryKey: testRunKeys.detail(testRunId),
    queryFn: () =>
      new ApiClientFactory().getTestRunsClient().getTestRun(testRunId),
    initialData: initialTestRun,
    // The server just fetched this -- trust it at mount instead of
    // immediately re-requesting the same data.
    refetchOnMount: false,
    // Accessibility mode: no updates on their own; the header's Refresh button
    // reloads instead (WCAG 2.2.2).
    refetchInterval: query => {
      if (accessibilityMode) return false;
      const status = query.state.data?.status?.name?.toLowerCase() ?? '';
      if (isTerminalRunStatus(status)) return false;
      return isConnected ? LIVE_SAFETY_POLL_MS : POLL_MS;
    },
  });

  const status = data?.status?.name?.toLowerCase() ?? '';
  const terminal = isTerminalRunStatus(status);
  const projectId = data?.project_id;
  useEffect(() => {
    if (accessibilityMode || terminal || !isConnected || !projectId) return;
    const channel = `test_run:${testRunId}`;
    subscribeToChannel(channel, projectId);
    const unsubscribe = subscribe(
      EventType.TEST_RUN_PROGRESSED,
      (msg: WebSocketMessage) => {
        if (msg.channel !== channel) return;
        if (!statusMayHaveMoved(status, msg.payload)) return;
        void queryClient.invalidateQueries({
          queryKey: testRunKeys.detail(testRunId),
        });
      }
    );
    return () => {
      unsubscribe();
      unsubscribeFromChannel(channel);
    };
  }, [
    accessibilityMode,
    terminal,
    isConnected,
    projectId,
    status,
    testRunId,
    subscribe,
    subscribeToChannel,
    unsubscribeFromChannel,
    queryClient,
  ]);

  return data;
}
