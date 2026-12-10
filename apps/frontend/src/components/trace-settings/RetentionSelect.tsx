'use client';

import * as React from 'react';
import { MenuItem, TextField } from '@mui/material';
import { DeleteModal } from '@/components/common/DeleteModal';
import { useNotifications } from '@/components/common/NotificationContext';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import {
  INHERIT,
  formatRetention,
  retentionChoices,
  shortestRetention,
} from './trace-settings';
import { inheritOption, renderSettingValue } from './inheritOption';

interface PendingChange {
  days: number | null;
  traces: number;
  window: number;
}

/**
 * Picks how long traces are kept. A choice that keeps them for less time than now
 * asks first, with the number of traces the next nightly sweep would delete.
 */
export default function RetentionSelect({
  labelId,
  value,
  inheritLabel,
  inheritDetail,
  inherited,
  ceiling,
  projectId,
  scopeName,
  disabled,
  onSave,
}: {
  labelId: string;
  /** The window chosen at this level, `null` when it inherits. */
  value: number | null;
  /** The option that clears the choice, e.g. "Organization default". */
  inheritLabel: string;
  /** What that option keeps, e.g. "14 days" or "No limit". */
  inheritDetail: string;
  /** The window that applies with nothing chosen here, `null` for none. */
  inherited: number | null;
  /** The longest choice offered, `null` for no limit. */
  ceiling: number | null;
  /** Previews one project's setting; unset previews the organization's. */
  projectId?: string;
  /** What the dialog says the traces belong to, e.g. the project's name. */
  scopeName: string;
  disabled?: boolean;
  onSave: (days: number | null) => Promise<void>;
}) {
  const notifications = useNotifications();
  const [pending, setPending] = React.useState<PendingChange | null>(null);
  const [busy, setBusy] = React.useState(false);

  const current = shortestRetention(value, inherited);
  const choices = retentionChoices(ceiling, inherited, value);

  const save = async (days: number | null) => {
    setBusy(true);
    try {
      await onSave(days);
      setPending(null);
    } catch (err: unknown) {
      notifications.show(
        err instanceof Error ? err.message : 'Could not save the retention',
        { severity: 'error' }
      );
    } finally {
      setBusy(false);
    }
  };

  const choose = async (raw: string) => {
    const days = raw === INHERIT ? null : Number(raw);
    if (days === value) return;
    const window = shortestRetention(days, inherited);
    if (window === null || (current !== null && window >= current)) {
      await save(days);
      return;
    }
    setBusy(true);
    try {
      const traces = await new ApiClientFactory()
        .getOrganizationsClient()
        .previewTraceRetention(days, projectId);
      if (traces === 0) await save(days);
      else setPending({ days, traces, window });
    } catch (err: unknown) {
      notifications.show(
        err instanceof Error ? err.message : 'Could not count the traces',
        { severity: 'error' }
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <TextField
        select
        fullWidth
        size="small"
        value={value === null ? INHERIT : String(value)}
        onChange={event => void choose(event.target.value)}
        disabled={disabled || busy}
        slotProps={{
          select: {
            labelId,
            displayEmpty: true,
            renderValue: renderSettingValue(
              raw => formatRetention(Number(raw)),
              inheritDetail
            ),
          },
        }}
      >
        {inheritOption(inheritLabel, inheritDetail)}
        {choices.map(days => (
          <MenuItem key={days} value={String(days)}>
            {formatRetention(days)}
          </MenuItem>
        ))}
      </TextField>
      <DeleteModal
        open={pending !== null}
        onClose={() => setPending(null)}
        onConfirm={() => pending && void save(pending.days)}
        isLoading={busy}
        title={
          pending
            ? `Keep traces for ${formatRetention(pending.window)}?`
            : undefined
        }
        message={
          pending
            ? `About ${pending.traces.toLocaleString()} ${pending.traces === 1 ? 'trace' : 'traces'} in ${scopeName} are older than ${formatRetention(pending.window)}. They will be deleted tonight and cannot be restored.`
            : undefined
        }
        confirmButtonText={busy ? 'Saving...' : 'Delete older traces'}
      />
    </>
  );
}
