'use client';

import { useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { useQueryClient } from '@tanstack/react-query';
import RunAgainDialog from '@/components/common/RunAgainDialog';
import { testRunKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  RunAgainRequest,
  TestRunDetail,
} from '@/utils/api-client/interfaces/test-run';
import { watchRunHref } from '@/utils/test-run-batch';

/** Run again for one run: starts the new run and opens it. */
export default function TestRunRunAgain({
  testRun,
  open,
  onClose,
  onChangeSettings,
}: {
  testRun: TestRunDetail;
  open: boolean;
  onClose: () => void;
  onChangeSettings?: () => void;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const testRunId = testRun.id;

  const runAgain = useCallback(
    async (request: RunAgainRequest) => {
      const started = await new ApiClientFactory()
        .getTestRunsClient()
        .runAgain(testRunId, request);
      void queryClient.invalidateQueries({ queryKey: testRunKeys.all() });
      router.push(watchRunHref(started.test_run_id));
    },
    [testRunId, queryClient, router]
  );

  return (
    <RunAgainDialog
      open={open}
      onClose={onClose}
      description="Start a new run with this run's test set, endpoint and settings."
      usesExperiment={Boolean(
        testRun.experiment_id || testRun.run_config?.parameter_experiment_id
      )}
      onRunAgain={runAgain}
      onChangeSettings={onChangeSettings}
    />
  );
}
