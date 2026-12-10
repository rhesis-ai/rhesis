'use client';

import type React from 'react';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import Tooltip from '@mui/material/Tooltip';
import Chip from '@mui/material/Chip';
import ScheduleIcon from '@mui/icons-material/Schedule';
import WorkspacesIcon from '@mui/icons-material/WorkspacesOutlined';
import Link from 'next/link';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import type { TestRunBatchSummary } from '@/utils/api-client/interfaces/test-run-batch';
import { SCHEDULE_TRIGGER, scheduleLink } from '@/constants/test-run-schedules';
import { batchTitle } from '@/utils/test-run-batch';

export interface RunSchedule {
  id: string;
  name: string;
}

/** The schedule that started this run, if any and if it still exists. */
export function scheduleOf(run: TestRunDetail): RunSchedule | null {
  if (run.attributes?.trigger !== SCHEDULE_TRIGGER.SCHEDULE) return null;
  const config = run.test_configuration;
  const schedule = config?.attributes?.schedule;
  if (!config?.id || typeof schedule !== 'object' || schedule === null) {
    return null;
  }
  const name = (schedule as { name?: unknown }).name;
  return typeof name === 'string' ? { id: String(config.id), name } : null;
}

export interface RunBatch {
  batchId: string;
  label: string;
}

/** The batch of runs this run started with, if it was one of several. */
export function batchOf(run: TestRunDetail): RunBatch | null {
  const attributes = run.attributes ?? {};
  const batchId = attributes.batch_id;
  if (typeof batchId !== 'string' || !batchId) return null;
  const tag = attributes.batch_set_tag;
  const name = attributes.batch_name;
  const index = Number(attributes.batch_index);
  const size = Number(attributes.batch_size);
  const position =
    Number.isFinite(index) && Number.isFinite(size) && size > 0
      ? `${index + 1} of ${size}`
      : null;
  const label = [
    typeof name === 'string' && name ? name : null,
    typeof tag === 'string' && tag ? `Sets tagged ${tag}` : null,
    position,
  ]
    .filter(Boolean)
    .join(' · ');
  return { batchId, label: label || 'Batch of runs' };
}

/** A list row standing in for a whole batch: the batch mark first, then its name and size. */
export function BatchNameCell({ batch }: { batch: TestRunBatchSummary }) {
  const runs = `${batch.run_count} run${batch.run_count === 1 ? '' : 's'}`;
  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        gap: 0.75,
        height: '100%',
        minWidth: 0,
      }}
    >
      <WorkspacesIcon
        titleAccess="Batch"
        sx={{
          color: 'primary.main',
          fontSize: theme => theme.typography.body1.fontSize,
          flexShrink: 0,
        }}
      />
      <Typography variant="body2" noWrap sx={{ fontWeight: 'medium' }}>
        {batchTitle(batch)}
      </Typography>
      <Chip
        label={runs}
        size="small"
        variant="outlined"
        sx={{ flexShrink: 0, height: 20, '& .MuiChip-label': { px: 0.75 } }}
      />
    </Box>
  );
}

export default function RunNameCell({
  name,
  schedule,
}: {
  name: string;
  schedule: RunSchedule | null;
}) {
  if (!schedule) return <>{name}</>;
  return (
    <WithOrigin
      name={name}
      icon={<ScheduleIcon sx={{ fontSize: 'inherit' }} />}
      title={`From schedule: ${schedule.name}`}
      href={scheduleLink(schedule.id)}
    />
  );
}

/** The run's name, with a small mark after it for the schedule that started it.
 *
 * On one line, so rows keep one height; the mark carries the full wording in its
 * tooltip and its accessible name.
 */
function WithOrigin({
  name,
  icon,
  title,
  href,
}: {
  name: string;
  icon: React.ReactNode;
  title: string;
  href: string;
}) {
  return (
    <Box
      sx={{
        display: 'flex',
        alignItems: 'center',
        gap: 0.5,
        height: '100%',
        minWidth: 0,
      }}
    >
      <Typography variant="body2" noWrap>
        {name}
      </Typography>
      <Tooltip title={title}>
        <Box
          component={Link}
          href={href}
          aria-label={title}
          onClick={event => event.stopPropagation()}
          sx={{
            display: 'inline-flex',
            alignItems: 'center',
            color: 'text.secondary',
            fontSize: theme => theme.typography.body2.fontSize,
            flexShrink: 0,
            '&:hover': { color: 'primary.main' },
          }}
        >
          {icon}
        </Box>
      </Tooltip>
    </Box>
  );
}
