'use client';

import { useEffect } from 'react';
import { useLiveTestRun } from '@/hooks/useLiveTestRun';
import { isTerminalRunStatus } from '@/constants/test-runs';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';

interface ExplorerRunWatcherProps {
  run: TestRunDetail;
  onDone: (testRunId: string) => void;
}

/** Watches one run Explorer started and says when it reaches a terminal status. */
export default function ExplorerRunWatcher({
  run,
  onDone,
}: ExplorerRunWatcherProps) {
  const live = useLiveTestRun(run.id, run);
  const status = live?.status?.name?.toLowerCase() ?? '';
  useEffect(() => {
    if (isTerminalRunStatus(status)) onDone(run.id);
  }, [status, run.id, onDone]);
  return null;
}
