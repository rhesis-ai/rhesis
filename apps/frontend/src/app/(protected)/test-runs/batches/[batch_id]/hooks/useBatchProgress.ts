'use client';

import { useEffect, useMemo, useState } from 'react';
import { useQueries, useQueryClient } from '@tanstack/react-query';
import { testRunBatchKeys } from '@/constants/query-keys';
import {
  BATCH_BACKSTOP_REFETCH_MS,
  BATCH_REFETCH_MS,
  BATCH_RUNNING_STATUSES,
} from '@/constants/test-run-batches';
import { useWebSocketContext } from '@/contexts/WebSocketContext';
import { EventType } from '@/utils/websocket/types';
import { useAccessibilityMode } from '@/hooks/useAccessibilityMode';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { VerdictMatrix } from '@/utils/api-client/interfaces/test-run';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';
import {
  withMetriclessRows,
  type CellState,
} from '@/app/(protected)/test-runs/[identifier]/components/summary/verdict-model';
import {
  buildTimingMap,
  computeGroupRollup,
  timelineDuration,
} from '@/app/(protected)/test-runs/[identifier]/components/summary/verdict-timeline';

const DS_PER_SECOND = 10;
const MS_PER_SECOND = 1000;

export interface BatchRunProgress {
  runId: string;
  label: string;
  /** Cell states at a moment on the *batch* clock. */
  cellsAt: (t: number) => CellState[];
  /** Repaint trigger for VerdictStrip. */
  dataVersion: number;
  total: number;
}

export interface BatchProgress {
  runs: BatchRunProgress[];
  /** Still going, so the clock should advance. */
  active: boolean;
  /** How far into the batch the server is, in seconds. */
  serverElapsed: number | null;
  /** Total batch length once every run has finished. */
  runDuration: number | null;
  isLoading: boolean;
}

const EMPTY: CellState[] = [];

/**
 * Per-test timing is keyed by test id purely as a join between the timing
 * columns and the verdict rows, and as a jitter seed. A batch strip never
 * needs the ids themselves, so it fetches with ?columns=none and joins on
 * position instead, which keeps a long set's id array off every poll.
 */
const positionalIds = (count: number): string[] =>
  Array.from({ length: count }, (_, i) => String(i));

/**
 * Every run in a batch on one timeline, so the strips read as runs happening
 * side by side rather than each replaying from its own zero.
 *
 * Each run's matrix reports deciseconds from that run's own start, so a run
 * the worker picked up later is shifted by the gap between its start and the
 * batch's first start.
 */
export function useBatchProgress(batch: TestRunBatchDetail): BatchProgress {
  const accessibilityMode = useAccessibilityMode();
  const queryClient = useQueryClient();
  const { isConnected, subscribe, subscribeToChannel, unsubscribeFromChannel } =
    useWebSocketContext();
  const batchRunning = BATCH_RUNNING_STATUSES.includes(batch.status);
  const runs = batch.runs;
  const batchId = batch.batch_id;

  const [subscriptionFailed, setSubscriptionFailed] = useState(false);
  useEffect(() => setSubscriptionFailed(false), [batchId]);
  const liveUpdates = !accessibilityMode && isConnected && !subscriptionFailed;

  const results = useQueries({
    queries: runs.map(run => ({
      queryKey: testRunBatchKeys.runMatrix(run.id),
      queryFn: () =>
        new ApiClientFactory()
          .getTestRunsClient()
          .getVerdictMatrix(run.id, 'none'),
      // Accessibility mode: nothing updates on its own (WCAG 2.2.2). With the
      // socket up, ticks drive the refetch and this is only a backstop: a run
      // whose last tick went missing would otherwise sit mid-flight forever,
      // since the batch stops polling as soon as it reads as finished.
      refetchInterval: (query: { state: { data?: VerdictMatrix } }) => {
        if (accessibilityMode || query.state.data?.is_terminal) {
          return false as const;
        }
        return liveUpdates ? BATCH_BACKSTOP_REFETCH_MS : BATCH_REFETCH_MS;
      },
    })),
  });

  const matrices = results.map(result => result.data);
  const isLoading = results.some(result => result.isLoading);

  // Channels can only be joined once a run's grid has named its project.
  const channels = runs
    .map((run, index) => ({
      runId: run.id,
      projectId: matrices[index]?.project_id,
    }))
    .filter((entry): entry is { runId: string; projectId: string } =>
      Boolean(entry.projectId)
    );
  const channelKey = channels.map(c => `${c.runId}:${c.projectId}`).join(',');

  useEffect(() => {
    if (!liveUpdates) return;
    for (const { runId, projectId } of channels) {
      subscribeToChannel(`test_run:${runId}`, projectId);
    }
    return () => {
      for (const { runId } of channels) {
        unsubscribeFromChannel(`test_run:${runId}`);
      }
    };
    // `channels` is rebuilt every render; channelKey is what actually changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveUpdates, channelKey, subscribeToChannel, unsubscribeFromChannel]);

  // A run's progress tick refreshes that run's grid *and* the batch, so the
  // KPI cards, the runs table and the strips all move on the same beat rather
  // than drifting up to a poll apart.
  useEffect(() => {
    if (!liveUpdates) return;
    const runIds = new Set(
      channelKey.split(',').map(entry => entry.split(':')[0])
    );

    const unsubProgress = subscribe(
      EventType.TEST_RUN_PROGRESSED,
      (message: { channel?: string | null }) => {
        const runId = message.channel?.replace('test_run:', '');
        if (!runId || !runIds.has(runId)) return;
        void queryClient.invalidateQueries({
          queryKey: testRunBatchKeys.runMatrix(runId),
        });
        void queryClient.invalidateQueries({
          queryKey: testRunBatchKeys.detail(batchId),
        });
      }
    );
    const unsubError = subscribe(EventType.SUBSCRIPTION_ERROR, () =>
      setSubscriptionFailed(true)
    );
    return () => {
      unsubProgress();
      unsubError();
    };
  }, [liveUpdates, channelKey, batchId, subscribe, queryClient]);

  // What the strips read from each grid, as a key, so the memo below re-runs
  // when a run moves and not on a poll that changed nothing. Not the grid's
  // `version`: the server leaves it at 0, and a batch stops polling as soon as
  // it reads as finished, so the last grid arriving terminal a beat later
  // would move nothing the memo watches and the strips would never settle.
  const grids = matrices
    .map(matrix =>
      matrix
        ? [
            matrix.is_terminal ? 'T' : '-',
            matrix.elapsed_ds ?? '',
            matrix.test_status,
            matrix.rows.map(row => row.verdicts).join('/'),
          ].join(':')
        : ''
    )
    .join(',')
    .concat(`|${runs.map(run => run.id).join(',')}`);

  return useMemo(() => {
    // The batch's origin is its earliest run start; a run still queued has no
    // start yet and sits at the origin until it gets one.
    const startedAt = runs.map(run =>
      run.started_at ? Date.parse(run.started_at) : null
    );
    const known = startedAt.filter((ms): ms is number => ms !== null);
    const origin = known.length > 0 ? Math.min(...known) : null;

    let serverElapsed: number | null = null;
    let batchDuration = 0;
    let everyRunTerminal = true;

    const progress: BatchRunProgress[] = runs.map((run, index) => {
      const matrix = matrices[index];
      const label = run.test_set?.name ?? run.name ?? run.id;
      const offset =
        origin === null || startedAt[index] === null
          ? 0
          : (startedAt[index] - origin) / MS_PER_SECOND;

      // A run whose grid failed to load keeps its row, empty, rather than
      // dropping out of a list the rest of the page still shows it in.
      if (!matrix) {
        return {
          runId: run.id,
          label,
          cellsAt: () => EMPTY,
          dataVersion: 0,
          total: 0,
        };
      }

      if (!matrix.is_terminal) everyRunTerminal = false;

      const testIds = positionalIds(matrix.test_status.length);
      const timings = buildTimingMap(
        testIds,
        matrix.test_started_ds,
        matrix.test_generated_ds,
        matrix.test_resolved_ds,
        matrix.is_terminal
      );
      const rows = withMetriclessRows(matrix.requirements, matrix.rows);

      if (typeof matrix.elapsed_ds === 'number') {
        const elapsed = offset + matrix.elapsed_ds / DS_PER_SECOND;
        serverElapsed = Math.max(serverElapsed ?? 0, elapsed);
      }
      batchDuration = Math.max(
        batchDuration,
        offset + timelineDuration(timings)
      );

      return {
        runId: run.id,
        label,
        cellsAt: (t: number) =>
          computeGroupRollup(rows, testIds, timings, t - offset),
        dataVersion: matrix.version,
        total: testIds.length,
      };
    });

    return {
      runs: progress,
      active: batchRunning || !everyRunTerminal,
      serverElapsed,
      // Zero where no run recorded timing: the strips render settled, and the
      // clock settles with them instead of ticking on with nothing to show.
      runDuration: everyRunTerminal ? batchDuration : null,
      isLoading,
    };
    // `grids` stands in for the matrices, which are new objects on every
    // poll even when nothing about them changed.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runs, grids, batchRunning, isLoading]);
}
