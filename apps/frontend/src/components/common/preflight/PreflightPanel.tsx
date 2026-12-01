'use client';

import React, {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { Box, LinearProgress, Typography } from '@mui/material';
import { useWebSocket } from '@/hooks/useWebSocket';
import { CheckList } from '@/components/common/preflight/CheckList';
import { PreflightSkeleton } from '@/components/common/preflight/PreflightSkeleton';
import { TestSetTable } from '@/components/common/preflight/TestSetTable';
import {
  CheckState,
  PER_TEST_SET_CHECK_ORDER,
  PreflightOutcome,
  SHARED_CHECK_ORDER,
  TestSetGroup,
} from '@/components/common/preflight/types';
import { BORDER_RADIUS } from '@/styles/theme';
import type { PreflightCheckInfo } from '@/utils/api-client/preflight-client';
import {
  EventType,
  PreflightCheckUpdatePayload,
  PreflightCompletePayload,
  WebSocketMessage,
} from '@/utils/websocket/types';

/**
 * Shared checks to hold space for before the request answers: the endpoint and the
 * evaluation model. The execution model joins them only when a multi-turn test set
 * is in the run, which is not known until the answer comes back.
 */
const SKELETON_SHARED_ROWS = 2;

interface PreflightPanelProps {
  correlationId: string;
  /** The checks the POST said it would run; empty until it answers. */
  initialChecks: PreflightCheckInfo[];
  /** How many test sets this run covers, known before the checks come back. */
  testSetCount: number;
  /** What the run came to, held by the caller so it can gate the Run button. */
  outcome: PreflightOutcome | null;
  /** Called once the WebSocket is up, to fire the request the checks report on. */
  onStart: () => void;
  onOutcome: (outcome: PreflightOutcome) => void;
}

function toCheckState(p: PreflightCheckUpdatePayload): CheckState {
  const key = p.composite_key || p.check_id;
  return {
    check_id: p.check_id,
    label: p.label,
    status: p.status,
    message: p.message,
    detail: p.detail,
    composite_key: key,
    test_set_id: p.test_set_id,
    test_set_name: p.test_set_name,
  };
}

export function PreflightPanel({
  correlationId,
  initialChecks,
  testSetCount,
  outcome,
  onStart,
  onOutcome,
}: PreflightPanelProps) {
  const [checks, setChecks] = useState<Map<string, CheckState>>(new Map());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  // Through refs, so a caller that rebuilds these every render does not make the
  // WebSocket handlers change identity and resubscribe the channel.
  const onStartRef = useRef(onStart);
  const onOutcomeRef = useRef(onOutcome);
  useEffect(() => {
    onStartRef.current = onStart;
    onOutcomeRef.current = onOutcome;
  });

  useEffect(() => {
    setChecks(new Map());
    setExpanded(new Set());
  }, [correlationId]);

  const channels = useMemo(
    () => [`preflight:${correlationId}`],
    [correlationId]
  );

  const upsertChecks = useCallback((items: PreflightCheckUpdatePayload[]) => {
    setChecks(prev => {
      const next = new Map(prev);
      for (const item of items) {
        const state = toCheckState(item);
        next.set(state.composite_key, state);
      }
      return next;
    });
  }, []);

  // Handlers are registered per event type, not per channel, and dropping a
  // channel is a server round trip: a late event from the previous run can still
  // arrive here. Its correlation id is what tells the two runs apart.
  const isThisRun = (payload?: { correlation_id?: string }) =>
    payload?.correlation_id === correlationId;

  const handleCheckUpdate = useCallback(
    (msg: WebSocketMessage) => {
      const payload = msg.payload as unknown as PreflightCheckUpdatePayload;
      if (!payload?.check_id || !isThisRun(payload)) return;
      upsertChecks([payload]);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- isThisRun reads correlationId
    [upsertChecks, correlationId]
  );

  const handleComplete = useCallback(
    (msg: WebSocketMessage) => {
      const payload = msg.payload as unknown as PreflightCompletePayload;
      if (!payload || !isThisRun(payload)) return;
      if (payload.checks?.length) upsertChecks(payload.checks);
      onOutcomeRef.current({
        kind: payload.failed > 0 ? 'failed' : payload.summary,
        passed: payload.passed,
        failed: payload.failed,
        warnings: payload.warnings,
      });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- isThisRun reads correlationId
    [upsertChecks, correlationId]
  );

  const wsOptions = useMemo(
    () => ({
      channels,
      eventHandlers: {
        [EventType.PREFLIGHT_CHECK_UPDATE]: handleCheckUpdate,
        [EventType.PREFLIGHT_COMPLETE]: handleComplete,
      },
    }),
    [channels, handleCheckUpdate, handleComplete]
  );

  const { isConnected } = useWebSocket(wsOptions);

  const startedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!isConnected || startedRef.current === correlationId) return;
    startedRef.current = correlationId;
    onStartRef.current();
  }, [isConnected, correlationId]);

  // Seed the rows the POST promised, so every check is listed before it reports.
  useEffect(() => {
    if (initialChecks.length === 0) return;
    setChecks(prev => {
      const next = new Map(prev);
      for (const c of initialChecks) {
        const key = c.composite_key || c.check_id;
        if (next.has(key)) continue;
        next.set(
          key,
          toCheckState({
            check_id: c.check_id,
            label: c.label,
            status: c.applicable ? 'running' : 'skipped',
            message: c.applicable ? undefined : 'Not applicable',
            composite_key: key,
            test_set_id: c.test_set_id,
            test_set_name: c.test_set_name,
            correlation_id: correlationId,
          })
        );
      }
      return next;
    });
  }, [initialChecks, correlationId]);

  const checkCount = initialChecks.length || checks.size;
  useEffect(() => {
    if (outcome) return;
    const timeout = Math.max(60_000, checkCount * 10_000);
    const timer = setTimeout(
      () =>
        onOutcomeRef.current({
          kind: 'timeout',
          passed: 0,
          failed: 0,
          warnings: 0,
        }),
      timeout
    );
    return () => clearTimeout(timer);
  }, [outcome, checkCount, correlationId]);

  const checkList = useMemo(() => Array.from(checks.values()), [checks]);

  // Shared checks stay a list; per-test-set ones become table rows.
  const { sharedChecks, testSetGroups } = useMemo(() => {
    const shared: CheckState[] = [];
    const byTestSet = new Map<string, TestSetGroup>();

    for (const check of checkList) {
      if (!check.test_set_id) {
        shared.push(check);
        continue;
      }
      const group = byTestSet.get(check.test_set_id) ?? {
        id: check.test_set_id,
        name: check.test_set_name || check.test_set_id,
        checks: [],
      };
      group.checks.push(check);
      byTestSet.set(check.test_set_id, group);
    }

    // Fixed order, not the order they happen to report in.
    const rankIn = (order: string[], id: string) => {
      const index = order.indexOf(id);
      return index === -1 ? order.length : index;
    };
    const rank = (id: string) => rankIn(PER_TEST_SET_CHECK_ORDER, id);
    shared.sort(
      (a, b) =>
        rankIn(SHARED_CHECK_ORDER, a.check_id) -
        rankIn(SHARED_CHECK_ORDER, b.check_id)
    );
    const groups = Array.from(byTestSet.values());
    for (const group of groups) {
      group.checks.sort((a, b) => rank(a.check_id) - rank(b.check_id));
    }

    return { sharedChecks: shared, testSetGroups: groups };
  }, [checkList]);

  const toggleExpanded = useCallback((key: string) => {
    setExpanded(prev => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);

  const useTable = testSetCount > 1;
  const done = checkList.filter(c => c.status !== 'running').length;

  type StatusLine = {
    color: string;
    progressColor: 'primary' | 'success' | 'warning' | 'error';
    text: string;
  };

  // One line, so the panel does not grow a row when the wording changes.
  const statusLine = (): StatusLine => {
    switch (outcome?.kind) {
      case 'timeout':
        return {
          color: 'error.main',
          progressColor: 'error',
          text: 'Preflight checks timed out. The server may be unreachable.',
        };
      case 'passed':
        return {
          color: 'success.main',
          progressColor: 'success',
          text: 'All checks passed.',
        };
      case 'failed':
        return {
          color: 'error.main',
          progressColor: 'error',
          text: `${outcome.failed} check(s) failed. Go back and fix the configuration.`,
        };
      case 'warning':
        return {
          color: 'warning.main',
          progressColor: 'warning',
          text: `${outcome.warnings} warning(s) detected. You can still execute.`,
        };
      default:
        return {
          color: 'text.secondary',
          progressColor: 'primary',
          text:
            checkList.length === 0
              ? 'Starting checks…'
              : `${done} of ${checkList.length} checks complete…`,
        };
    }
  };

  const status = statusLine();

  const total = checkList.length;
  const running = !outcome;

  return (
    <Box>
      <Typography
        variant="body2"
        color={status.color}
        role="status"
        aria-live="polite"
        sx={{ mb: 1 }}
      >
        {status.text}
      </Typography>
      {/* The one moving part on screen: each check shows a still marker until it
          reports. It stays after the run, full and recoloured, rather than
          unmounting and pulling everything below it up a row. */}
      <LinearProgress
        variant={running && total === 0 ? 'indeterminate' : 'determinate'}
        value={running ? (total > 0 ? (done / total) * 100 : 0) : 100}
        color={status.progressColor}
        aria-label="Preflight checks progress"
        sx={{ mb: 2, borderRadius: BORDER_RADIUS.pill }}
      />
      {checkList.length === 0 ? (
        <PreflightSkeleton
          sharedRows={SKELETON_SHARED_ROWS}
          testSetCount={testSetCount}
          checksPerTestSet={PER_TEST_SET_CHECK_ORDER.length}
        />
      ) : (
        <>
          {/* Every check keeps a description line, pending or reported, so the
              block below it does not move when one comes back. */}
          <CheckList
            checks={sharedChecks}
            expanded={expanded}
            onToggle={toggleExpanded}
          />
          {testSetGroups.length > 0 &&
            (useTable ? (
              <TestSetTable
                groups={testSetGroups}
                expanded={expanded}
                onToggle={toggleExpanded}
              />
            ) : (
              testSetGroups.map(group => (
                <CheckList
                  key={group.id}
                  checks={group.checks}
                  expanded={expanded}
                  onToggle={toggleExpanded}
                />
              ))
            ))}
        </>
      )}
    </Box>
  );
}
