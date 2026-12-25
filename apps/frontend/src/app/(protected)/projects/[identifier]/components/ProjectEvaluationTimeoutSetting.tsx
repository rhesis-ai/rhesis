'use client';

import * as React from 'react';
import { InputAdornment, TextField } from '@mui/material';
import type { Project } from '@/utils/api-client/interfaces/project';
import { useNotifications } from '@/components/common/NotificationContext';

export const EVALUATION_TIMEOUT_KEY = 'evaluation_timeout';

function storedSeconds(project: Project, maxSeconds: number | null): string {
  const value = project.attributes?.[EVALUATION_TIMEOUT_KEY];

  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value <= 0) {
    return '';
  }

  return String(maxSeconds === null ? value : Math.min(value, maxSeconds));
}

export default function ProjectEvaluationTimeoutSetting({
  project,
  onProjectUpdate,
  disabled,
  labelId,
  defaultSeconds,
  maxSeconds,
}: {
  project: Project;
  onProjectUpdate: (update: Partial<Project>) => Promise<boolean>;
  disabled?: boolean;
  labelId: string;
  defaultSeconds: number | null;
  maxSeconds: number | null;
}) {
  const notifications = useNotifications();
  const stored = storedSeconds(project, maxSeconds);
  const [value, setValue] = React.useState(stored);
  const [saving, setSaving] = React.useState(false);

  React.useEffect(() => setValue(stored), [stored]);

  const seconds = Number(value);

  const invalid =
    value !== '' &&
    (!Number.isSafeInteger(seconds) ||
      seconds < 1 ||
      (maxSeconds !== null && seconds > maxSeconds));

  const save = async () => {
    if (
      disabled ||
      saving ||
      maxSeconds === null ||
      invalid ||
      value === stored
    ) {
      return;
    }

    const attributes = { ...(project.attributes || {}) };

    if (value === '') {
      delete attributes[EVALUATION_TIMEOUT_KEY];
    } else {
      attributes[EVALUATION_TIMEOUT_KEY] = seconds;
    }

    setSaving(true);

    try {
      if (!(await onProjectUpdate({ attributes }))) {
        throw new Error();
      }

      notifications.show('Evaluation timeout saved', {
        severity: 'success',
      });
    } catch {
      setValue(stored);

      notifications.show('Failed to save the evaluation timeout', {
        severity: 'error',
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <TextField
      type="number"
      size="small"
      value={value}
      placeholder={
        defaultSeconds === null ? 'Default' : `${defaultSeconds} (default)`
      }
      disabled={disabled || saving || maxSeconds === null}
      onChange={event => setValue(event.target.value)}
      onBlur={() => void save()}
      error={invalid}
      helperText={
        invalid
          ? `Enter a whole number between 1 and ${maxSeconds} seconds.`
          : maxSeconds !== null
            ? `Maximum: ${maxSeconds} seconds`
            : undefined
      }
      slotProps={{
        htmlInput: {
          min: 1,
          max: maxSeconds ?? undefined,
          step: 1,
          'aria-labelledby': labelId,
        },
        input: {
          endAdornment: <InputAdornment position="end">seconds</InputAdornment>,
        },
      }}
      fullWidth
    />
  );
}
