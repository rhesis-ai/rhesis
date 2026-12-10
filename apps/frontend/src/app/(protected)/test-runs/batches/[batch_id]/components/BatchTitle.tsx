'use client';

import { useState } from 'react';
import { Box, IconButton, TextField, Tooltip, Typography } from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import BaseDrawer from '@/components/common/BaseDrawer';
import { useCan } from '@/components/common/Can';
import { useNotifications } from '@/components/common/NotificationContext';
import { Capability } from '@/constants/capabilities';
import { testRunBatchKeys, testRunKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';

/** The batch page's h1, with a button to rename the batch. */
export default function BatchTitle({
  batch,
  title,
}: {
  batch: TestRunBatchDetail;
  title: string;
}) {
  const canRename = useCan(Capability.TestRun.UPDATE);
  const notifications = useNotifications();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState('');

  const rename = useMutation({
    mutationFn: (name: string) =>
      new ApiClientFactory()
        .getTestRunsClient()
        .renameBatch(batch.batch_id, name),
    onSuccess: renamed => {
      queryClient.setQueryData(
        testRunBatchKeys.detail(batch.batch_id),
        renamed
      );
      // The runs list shows the name too.
      void queryClient.invalidateQueries({ queryKey: testRunKeys.all() });
      notifications.show('Batch renamed', { severity: 'success' });
      setOpen(false);
    },
    onError: () =>
      notifications.show('Failed to rename the batch', { severity: 'error' }),
  });

  const trimmed = value.trim();
  // The field opens on the title shown, which is the set tag for a batch from before names.
  const unchanged = !trimmed || trimmed === (batch.name ?? title);
  const save = () => {
    if (unchanged) {
      setOpen(false);
      return;
    }
    rename.mutate(trimmed);
  };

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
            onClick={() => {
              setValue(batch.name ?? title);
              setOpen(true);
            }}
          >
            <EditIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      )}
      <BaseDrawer
        open={open}
        onClose={() => setOpen(false)}
        title="Rename Batch"
        onSave={save}
        saveDisabled={unchanged || rename.isPending}
        saveButtonText="Save"
      >
        <TextField
          // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
          autoFocus
          fullWidth
          id="batch-name"
          label="Name"
          value={value}
          onChange={event => setValue(event.target.value)}
          onKeyDown={event => {
            if (event.key === 'Enter') {
              event.preventDefault();
              save();
            }
          }}
          sx={{ flexShrink: 0 }}
        />
      </BaseDrawer>
    </Box>
  );
}
