'use client';

import * as React from 'react';
import TextField from '@mui/material/TextField';
import BaseDrawer from '@/components/common/BaseDrawer';
import { drawerOutlinedFieldSx } from '@/components/common/drawerFormFieldSx';
import { ApiClientFactory } from '@/utils/api-client/client-factory';

interface ExplorerCreateDrawerProps {
  open: boolean;
  onClose: () => void;
  onCreated: () => void;
  onNavigateToSession: (sessionId: string) => void;
}

/** Starts a new Explorer session: a name and an optional description. */
export default function ExplorerCreateDrawer({
  open,
  onClose,
  onCreated,
  onNavigateToSession,
}: ExplorerCreateDrawerProps) {
  const [name, setName] = React.useState('');
  const [description, setDescription] = React.useState('');
  const [submitError, setSubmitError] = React.useState<string | null>(null);
  const [submitting, setSubmitting] = React.useState(false);
  const submitErrorId = React.useId();
  const nameInvalid = !!submitError && !name.trim();

  React.useEffect(() => {
    if (!open) return;
    setName('');
    setDescription('');
    setSubmitError(null);
  }, [open]);

  const handleClose = () => {
    if (!submitting) onClose();
  };

  const handleCreate = async () => {
    const trimmedName = name.trim();
    if (!trimmedName) {
      setSubmitError('Name is required');
      return;
    }

    setSubmitting(true);
    setSubmitError(null);
    try {
      const client = new ApiClientFactory().getExplorerClient();
      const created = await client.createExplorerTestSet(
        trimmedName,
        description.trim() || undefined
      );
      onClose();
      onCreated();
      onNavigateToSession(created.id);
    } catch (err) {
      setSubmitError((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <BaseDrawer
      open={open}
      onClose={handleClose}
      title="New session"
      onSave={handleCreate}
      saveButtonText="Create"
      loadingText="Creating…"
      loading={submitting}
      error={submitError ?? undefined}
      errorId={submitErrorId}
    >
      <TextField
        // eslint-disable-next-line jsx-a11y/no-autofocus -- the user just opened this form
        autoFocus
        label="Name"
        fullWidth
        required
        value={name}
        onChange={e => setName(e.target.value)}
        error={nameInvalid}
        slotProps={{
          htmlInput: {
            'aria-describedby': nameInvalid ? submitErrorId : undefined,
          },
        }}
        sx={drawerOutlinedFieldSx}
      />
      <TextField
        label="Description"
        fullWidth
        multiline
        minRows={3}
        value={description}
        onChange={e => setDescription(e.target.value)}
      />
    </BaseDrawer>
  );
}
