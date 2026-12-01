'use client';

import { Chip, Typography } from '@mui/material';
import {
  RUN_STATUS_COLOR,
  RUN_STATUS_LABEL,
  type RunStatus,
} from '@/constants/test-runs';

const isRunStatus = (key: string): key is RunStatus => key in RUN_STATUS_LABEL;

/** A run's or a group's status, in the run page's colours and words. */
export default function RunStatusChip({ status }: { status: string | null }) {
  if (!status) {
    return (
      <Typography variant="body2" color="text.secondary">
        —
      </Typography>
    );
  }
  const key = status.toLowerCase();
  return (
    <Chip
      size="small"
      label={isRunStatus(key) ? RUN_STATUS_LABEL[key] : status}
      color={isRunStatus(key) ? RUN_STATUS_COLOR[key] : 'default'}
      variant="outlined"
    />
  );
}
