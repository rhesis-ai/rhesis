'use client';

import { Alert, Button } from '@mui/material';
import WorkspacesIcon from '@mui/icons-material/WorkspacesOutlined';
import Link from 'next/link';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { batchHref } from '@/utils/test-run-batch';
import { groupOf } from '../../components/RunNameCell';

/** Above the run's tabs when it is one run of a group started together. */
export default function RunGroupBanner({
  testRun,
}: {
  testRun: TestRunDetail;
}) {
  const group = groupOf(testRun);
  if (!group) return null;
  return (
    <Alert
      severity="info"
      icon={<WorkspacesIcon fontSize="inherit" />}
      sx={{ mb: 2 }}
      action={
        <Button
          component={Link}
          href={batchHref(group.batchId)}
          color="inherit"
          size="small"
        >
          View group
        </Button>
      }
    >
      Part of a group of runs: {group.label}
    </Alert>
  );
}
