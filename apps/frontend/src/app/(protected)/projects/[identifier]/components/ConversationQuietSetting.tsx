'use client';

import * as React from 'react';
import { InputAdornment, TextField } from '@mui/material';
import type { Project } from '@/utils/api-client/interfaces/project';

/** The project attribute the backend reads the quiet period from, in seconds. */
export const CONVERSATION_QUIET_SECONDS_KEY = 'conversation_quiet_seconds';
const MIN_MINUTES = 1;
const MAX_MINUTES = 1440;

function storedMinutes(project: Project): string {
  const seconds = Number(project.attributes?.[CONVERSATION_QUIET_SECONDS_KEY]);
  return Number.isFinite(seconds) && seconds > 0 ? String(seconds / 60) : '';
}

/**
 * How long a conversation must be quiet before its conversation metrics run. Empty
 * keeps the platform default. An app can end a conversation sooner with the SDK's
 * `end_conversation()`.
 */
export default function ConversationQuietSetting({
  project,
  onProjectUpdate,
  disabled,
}: {
  project: Project;
  onProjectUpdate: (update: Partial<Project>) => Promise<boolean>;
  disabled?: boolean;
}) {
  const stored = storedMinutes(project);
  const [value, setValue] = React.useState(stored);
  React.useEffect(() => setValue(stored), [stored]);

  const minutes = Number(value);
  const invalid =
    value !== '' &&
    (!Number.isFinite(minutes) ||
      minutes < MIN_MINUTES ||
      minutes > MAX_MINUTES);

  const save = async () => {
    if (invalid || value === stored) return;
    const attributes = { ...(project.attributes || {}) };
    if (value === '') delete attributes[CONVERSATION_QUIET_SECONDS_KEY];
    else attributes[CONVERSATION_QUIET_SECONDS_KEY] = Math.round(minutes * 60);
    await onProjectUpdate({ attributes });
  };

  return (
    <TextField
      label="Judge a conversation after it is quiet for"
      type="number"
      size="small"
      value={value}
      placeholder="5"
      disabled={disabled}
      onChange={event => setValue(event.target.value)}
      onBlur={() => void save()}
      error={invalid}
      helperText={
        invalid
          ? `Between ${MIN_MINUTES} and ${MAX_MINUTES} minutes.`
          : 'Conversation metrics wait this long after the last turn. Empty keeps the default of 5 minutes. An app can end a conversation sooner with end_conversation() in the SDK.'
      }
      slotProps={{
        htmlInput: { min: MIN_MINUTES, max: MAX_MINUTES, step: 1 },
        input: {
          endAdornment: <InputAdornment position="end">minutes</InputAdornment>,
        },
      }}
      sx={{ mt: 2, maxWidth: theme => theme.spacing(60) }}
      fullWidth
    />
  );
}
