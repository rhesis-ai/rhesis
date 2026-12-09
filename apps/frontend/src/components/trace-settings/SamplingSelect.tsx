'use client';

import * as React from 'react';
import { MenuItem, TextField } from '@mui/material';
import { useNotifications } from '@/components/common/NotificationContext';
import { INHERIT, formatRate, samplingChoices } from './trace-settings';

/** Picks the share of traces trace metrics judge. */
export default function SamplingSelect({
  labelId,
  value,
  inheritLabel,
  includeEvery,
  disabled,
  onSave,
}: {
  labelId: string;
  /** The rate chosen at this level, `null` when it inherits. */
  value: number | null;
  /** The option that clears the choice, e.g. "Organization default (100%)". */
  inheritLabel: string;
  /** Offer 100% as its own choice: a project can go back to every trace. */
  includeEvery: boolean;
  disabled?: boolean;
  onSave: (rate: number | null) => Promise<void>;
}) {
  const notifications = useNotifications();
  const [busy, setBusy] = React.useState(false);

  const choose = async (raw: string) => {
    const rate = raw === INHERIT ? null : Number(raw);
    if (rate === value) return;
    setBusy(true);
    try {
      await onSave(rate);
    } catch (err: unknown) {
      notifications.show(
        err instanceof Error ? err.message : 'Could not save the sampling rate',
        { severity: 'error' }
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <TextField
      select
      fullWidth
      size="small"
      value={value === null ? INHERIT : String(value)}
      onChange={event => void choose(event.target.value)}
      disabled={disabled || busy}
      slotProps={{ select: { labelId, displayEmpty: true } }}
    >
      <MenuItem value={INHERIT}>{inheritLabel}</MenuItem>
      {samplingChoices(value, includeEvery).map(rate => (
        <MenuItem key={rate} value={String(rate)}>
          {formatRate(rate)} of traces
        </MenuItem>
      ))}
    </TextField>
  );
}
