'use client';

import React, { useEffect, useState } from 'react';
import { useSession } from 'next-auth/react';
import TestResultDrawer from '@/app/(protected)/test-runs/[identifier]/components/TestResultDrawer';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { ExplorerResult } from '@/utils/api-client/interfaces/explorer';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

const LOAD_FAILED = 'The result could not be loaded.';

interface ExplorerResultDrawerProps {
  result: ExplorerResult | null;
  onClose: () => void;
  /** The result changed (an annotation overrode it); reload its row. */
  onChanged: () => void;
}

/** A session test's latest result in the run's own drawer, where a person overrides it. */
export default function ExplorerResultDrawer({
  result,
  onClose,
  onChanged,
}: ExplorerResultDrawerProps) {
  const { data: session } = useSession();
  const [detail, setDetail] = useState<TestResultDetail | null>(null);
  const [failed, setFailed] = useState(false);
  const resultId = result?.id ?? null;

  useEffect(() => {
    setDetail(null);
    setFailed(false);
    if (!resultId) return;
    let cancelled = false;
    new ApiClientFactory()
      .getTestResultsClient()
      .getTestResult(resultId)
      .then(found => {
        if (!cancelled) setDetail(found);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [resultId]);

  return (
    <TestResultDrawer
      open={resultId !== null}
      onClose={onClose}
      test={detail}
      loading={resultId !== null && detail === null && !failed}
      error={failed ? LOAD_FAILED : null}
      testRunId={result?.test_run_id ?? ''}
      onTestResultUpdate={updated => {
        setDetail(updated);
        onChanged();
      }}
      currentUserId={session?.user?.id ?? ''}
      currentUserName={session?.user?.name ?? ''}
      currentUserPicture={session?.user?.image ?? undefined}
      projectId={detail?.project_id ?? undefined}
    />
  );
}
