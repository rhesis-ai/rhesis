'use client';

import * as React from 'react';
import TextField from '@mui/material/TextField';
import Typography from '@mui/material/Typography';
import AutoFixHighIcon from '@mui/icons-material/AutoFixHigh';
import BaseDrawer from '@/components/common/BaseDrawer';
import { CODE_DESCRIPTION_MAX_LENGTH } from '@/utils/code-metric';

interface WriteCodeDrawerProps {
  open: boolean;
  onClose: () => void;
  /** There is code to change, not only the starter code. */
  edited: boolean;
  writing: boolean;
  error: string | null;
  onWrite: (description: string) => void;
}

/** Describe a check, and AI writes its code into the editor. */
export default function WriteCodeDrawer({
  open,
  onClose,
  edited,
  writing,
  error,
  onWrite,
}: WriteCodeDrawerProps) {
  const [description, setDescription] = React.useState('');
  React.useEffect(() => {
    if (open) setDescription('');
  }, [open]);

  return (
    <BaseDrawer
      open={open}
      onClose={() => {
        if (!writing) onClose();
      }}
      title={edited ? 'Change the code with AI' : 'Write the code with AI'}
      titleIcon={<AutoFixHighIcon color="primary" />}
      onSave={() => onWrite(description.trim())}
      saveDisabled={!description.trim()}
      saveButtonText={edited ? 'Change code' : 'Write code'}
      loading={writing}
      loadingText="Writing..."
      error={error}
      keepMounted={false}
    >
      <Typography variant="body2">
        {edited
          ? 'Say what to change, and AI edits the code in the editor. You can undo it there.'
          : 'Say what to check, and AI writes the code into the editor. You can change it afterwards.'}
      </Typography>
      <TextField
        fullWidth
        multiline
        minRows={4}
        label={edited ? 'What should change?' : 'What should it check?'}
        placeholder={
          edited
            ? 'e.g. Also accept an empty list'
            : 'e.g. The answer is valid JSON with an order_id'
        }
        value={description}
        onChange={event => setDescription(event.target.value)}
        helperText="AI also sees a few recent traces, to know what your data looks like."
        slotProps={{
          htmlInput: { maxLength: CODE_DESCRIPTION_MAX_LENGTH },
          inputLabel: { shrink: true },
        }}
      />
    </BaseDrawer>
  );
}
