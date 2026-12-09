'use client';

import * as React from 'react';
import { InputAdornment, TextField } from '@mui/material';
import type { Project } from '@/utils/api-client/interfaces/project';
import { useNotifications } from '@/components/common/NotificationContext';

/** The project attribute the backend reads the quiet period from, in seconds. */
export const CONVERSATION_QUIET_SECONDS_KEY = 'conversation_quiet_seconds';
const MIN_MINUTES = 1;
const MAX_MINUTES = 60;

/** The stored period in minutes, clamped as the backend clamps it. */
function storedMinutes(project: Project): string {
  const seconds = Number(project.attributes?.[CONVERSATION_QUIET_SECONDS_KEY]);
  if (!Number.isFinite(seconds) || seconds <= 0) return '';
  const minutes = Math.min(Math.max(seconds / 60, MIN_MINUTES), MAX_MINUTES);
  return String(Math.round(minutes));
}

/**
 * How long a conversation must be quiet before its conversation metrics run. Empty
 * keeps the platform default.
 */
export default function ConversationQuietSetting({
  project,
  onProjectUpdate,
  disabled,
  labelId,
  defaultMinutes,
}: {
  project: Project;
  onProjectUpdate: (update: Partial<Project>) => Promise<boolean>;
  disabled?: boolean;
  /** The element that labels the field; its help sits beside that label. */
  labelId: string;
  /** The platform default, shown while the project sets none. */
  defaultMinutes: number | null;
}) {
  const notifications = useNotifications();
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
    try {
      if (!(await onProjectUpdate({ attributes }))) throw new Error();
      notifications.show('Quiet period saved', { severity: 'success' });
    } catch {
      setValue(stored);
      notifications.show('Failed to save the quiet period', {
        severity: 'error',
      });
    }
  };

  return (
    <TextField
      type="number"
      size="small"
      value={value}
      placeholder={
        defaultMinutes === null ? 'Default' : `${defaultMinutes} (default)`
      }
      disabled={disabled}
      onChange={event => setValue(event.target.value)}
      onBlur={() => void save()}
      error={invalid}
      helperText={
        invalid
          ? `Between ${MIN_MINUTES} and ${MAX_MINUTES} minutes.`
          : undefined
      }
      slotProps={{
        htmlInput: {
          min: MIN_MINUTES,
          max: MAX_MINUTES,
          step: 1,
          'aria-labelledby': labelId,
        },
        input: {
          endAdornment: <InputAdornment position="end">minutes</InputAdornment>,
        },
      }}
      fullWidth
    />
  );
}
