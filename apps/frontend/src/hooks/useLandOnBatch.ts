'use client';

import { useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { batchHref, type BatchRunOutcome } from '@/utils/test-run-batch';

/** After the run drawer starts a batch of runs, open the batch's page. */
export function useLandOnBatch() {
  const router = useRouter();
  return useCallback(
    (outcome: BatchRunOutcome) => {
      if (outcome.batch_id) router.push(batchHref(outcome.batch_id));
    },
    [router]
  );
}
