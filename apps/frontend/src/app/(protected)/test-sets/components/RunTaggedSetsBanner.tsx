'use client';

import { Alert, Button } from '@mui/material';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';

interface Props {
  /** The single tag the list is narrowed to. */
  tag: string;
  onRun: () => void;
}

/** Offered when the list is narrowed to one tag, which is what a batch expands, so the
 * list is already showing what would run. No count here: the page is one page of
 * results, while the batch takes every set carrying the tag when it starts. The drawer
 * names those sets once it opens. */
export default function RunTaggedSetsBanner({ tag, onRun }: Props) {
  const canRun = useCan(Capability.TestRun.EXECUTE);
  if (!canRun) return null;

  return (
    <Alert
      severity="info"
      icon={false}
      sx={{ mb: 2 }}
      action={
        <Button
          color="inherit"
          size="small"
          startIcon={<PlayArrowIcon />}
          onClick={onRun}
        >
          Run batch
        </Button>
      }
    >
      Run every test set tagged <strong>{tag}</strong> together, as one batch.
    </Alert>
  );
}
