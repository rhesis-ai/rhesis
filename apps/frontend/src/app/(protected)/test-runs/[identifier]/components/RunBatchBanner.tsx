'use client';

import { Alert, Button } from '@mui/material';
import WorkspacesIcon from '@mui/icons-material/WorkspacesOutlined';
import Link from 'next/link';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { batchHref } from '@/utils/test-run-batch';
import { batchOf } from '../../components/RunNameCell';

/** Above the run's tabs when it is one run of a batch started together. */
export default function RunBatchBanner({
  testRun,
}: {
  testRun: TestRunDetail;
}) {
  const batch = batchOf(testRun);
  if (!batch) return null;
  return (
    <Alert
      severity="info"
      icon={<WorkspacesIcon fontSize="inherit" />}
      sx={{ mb: 2 }}
      action={
        <Button
          component={Link}
          href={batchHref(batch.batchId)}
          color="inherit"
          size="small"
        >
          View batch
        </Button>
      }
    >
      Part of a batch of runs: {batch.label}
    </Alert>
  );
}
