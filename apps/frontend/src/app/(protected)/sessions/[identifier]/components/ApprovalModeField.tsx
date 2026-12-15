'use client';

import * as React from 'react';
import { MenuItem, TextField } from '@mui/material';
import {
  APPROVAL_MODE,
  APPROVAL_MODE_LABEL,
  type ApprovalMode,
} from '@/constants/dev-sessions';

/** How often the coding agent must ask you. Only the developer can change it. */
export default function ApprovalModeField({
  mode,
  disabled,
  onChange,
}: {
  mode: string;
  disabled: boolean;
  onChange: (mode: ApprovalMode) => void;
}) {
  return (
    <TextField
      select
      size="small"
      label="The coding agent asks you"
      value={mode}
      disabled={disabled}
      onChange={event => onChange(event.target.value as ApprovalMode)}
      helperText="Only you can change this, here. The coding agent cannot."
      sx={{ mb: 3, minWidth: 320 }}
    >
      {Object.values(APPROVAL_MODE).map(value => (
        <MenuItem key={value} value={value}>
          {APPROVAL_MODE_LABEL[value]}
        </MenuItem>
      ))}
    </TextField>
  );
}
