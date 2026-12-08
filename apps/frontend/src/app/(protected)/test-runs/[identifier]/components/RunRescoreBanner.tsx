'use client';

import { Alert, Button } from '@mui/material';
import ReplayIcon from '@mui/icons-material/Replay';
import Link from 'next/link';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { RESCORE_COPY, rescoreOf } from '@/utils/run-rescore';

/** Above the run's tabs when the run judged stored traces again instead of calling its endpoint. */
export default function RunRescoreBanner({
  testRun,
}: {
  testRun: TestRunDetail;
}) {
  const origin = rescoreOf(testRun);
  if (!origin) return null;
  return (
    <Alert
      severity="info"
      icon={<ReplayIcon fontSize="inherit" />}
      sx={{ mb: 2 }}
      action={
        origin.href ? (
          <Button
            component={Link}
            href={origin.href}
            color="inherit"
            size="small"
          >
            {RESCORE_COPY.VIEW_RUN}
          </Button>
        ) : undefined
      }
    >
      {origin.label}
    </Alert>
  );
}
