'use client';

import { useEffect, useState } from 'react';
import { TextField } from '@mui/material';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import BaseDrawer from '@/components/common/BaseDrawer';
import { useNotifications } from '@/components/common/NotificationContext';
import { testRunBatchKeys, testRunKeys } from '@/constants/query-keys';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';
import { isImeComposing } from '@/utils/keyboard';

/** Renames a batch, from its page or from its row in the runs list. */
export default function RenameBatchDrawer({
  batchId,
  currentName,
  open,
  onClose,
  onRenamed,
}: {
  batchId: string;
  /** What the batch is called now; the field opens on it. */
  currentName: string;
  open: boolean;
  onClose: () => void;
  onRenamed?: (renamed: TestRunBatchDetail) => void;
}) {
  const notifications = useNotifications();
  const queryClient = useQueryClient();
  const [value, setValue] = useState(currentName);

  useEffect(() => {
    if (open) setValue(currentName);
  }, [open, currentName]);

  const rename = useMutation({
    mutationFn: (name: string) =>
      new ApiClientFactory().getTestRunsClient().renameBatch(batchId, name),
    onSuccess: renamed => {
      onRenamed?.(renamed);
      // The runs list and the batch's page both show the name.
      void queryClient.invalidateQueries({ queryKey: testRunKeys.all() });
      void queryClient.invalidateQueries({ queryKey: testRunBatchKeys.all() });
      notifications.show('Batch renamed', { severity: 'success' });
      onClose();
    },
    onError: () =>
      notifications.show('Failed to rename the batch', { severity: 'error' }),
  });

  const trimmed = value.trim();
  const unchanged = !trimmed || trimmed === currentName;
  const save = () => {
    if (unchanged) {
      onClose();
      return;
    }
    rename.mutate(trimmed);
  };

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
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
          if (event.key === 'Enter' && !isImeComposing(event)) {
            event.preventDefault();
            save();
          }
        }}
        sx={{ flexShrink: 0 }}
      />
    </BaseDrawer>
  );
}
