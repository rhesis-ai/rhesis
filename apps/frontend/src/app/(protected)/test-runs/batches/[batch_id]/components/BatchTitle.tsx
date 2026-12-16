'use client';

import { useState } from 'react';
import { Box, IconButton, Tooltip, Typography } from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import { useQueryClient } from '@tanstack/react-query';
import { useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { testRunBatchKeys } from '@/constants/query-keys';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';
import RenameBatchDrawer from '../../../components/RenameBatchDrawer';

/** The batch page's h1, with a button to rename the batch. */
export default function BatchTitle({
  batch,
  title,
}: {
  batch: TestRunBatchDetail;
  title: string;
}) {
  const canRename = useCan(Capability.TestRun.UPDATE);
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);

  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
      <Typography
        variant="h4"
        component="h1"
        noWrap
        sx={{ fontWeight: 700, color: theme => theme.palette.greyscale.title }}
      >
        {title}
      </Typography>
      {canRename && (
        <Tooltip title="Rename batch">
          <IconButton
            size="small"
            aria-label="Rename batch"
            onClick={() => setOpen(true)}
          >
            <EditIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      )}
      <RenameBatchDrawer
        batchId={batch.batch_id}
        // The title shown, which is the set tag for a batch from before names.
        currentName={batch.name ?? title}
        open={open}
        onClose={() => setOpen(false)}
        onRenamed={renamed =>
          queryClient.setQueryData(
            testRunBatchKeys.detail(batch.batch_id),
            renamed
          )
        }
      />
    </Box>
  );
}
