'use client';

import type React from 'react';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import ScheduleIcon from '@mui/icons-material/Schedule';
import WorkspacesIcon from '@mui/icons-material/WorkspacesOutlined';
import Link from 'next/link';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { SCHEDULE_TRIGGER, scheduleLink } from '@/constants/test-run-schedules';
import { batchHref } from '@/utils/test-run-batch';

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
  const index = Number(attributes.batch_index);
  const size = Number(attributes.batch_size);
  const position =
    Number.isFinite(index) && Number.isFinite(size) && size > 0
      ? `${index + 1} of ${size}`
      : null;
  const label = [
    typeof tag === 'string' && tag ? `Sets tagged ${tag}` : null,
    position,
  ]
    .filter(Boolean)
    .join(' · ');
  return { batchId, label: label || 'Batch of runs' };
}

export default function RunNameCell({
  name,
  schedule,
  batch = null,
}: {
  name: string;
  schedule: RunSchedule | null;
  batch?: RunBatch | null;
}) {
  if (batch) {
    return (
      <Caption
        name={name}
        icon={<WorkspacesIcon sx={{ fontSize: 'inherit' }} />}
        prefix="In batch:"
        title={`In batch: ${batch.label}`}
        href={batchHref(batch.batchId)}
        label={batch.label}
      />
    );
  }
  if (!schedule) return <>{name}</>;
  return (
    <Caption
      name={name}
      icon={<ScheduleIcon sx={{ fontSize: 'inherit' }} />}
      prefix="From schedule:"
      title={`From schedule: ${schedule.name}`}
      href={scheduleLink(schedule.id)}
      label={schedule.name}
    />
  );
}

/** The run's name, with a linked line under it saying where it came from. */
function Caption({
  name,
  icon,
  prefix,
  title,
  href,
  label,
}: {
  name: string;
  icon: React.ReactNode;
  prefix: string;
  title: string;
  href: string;
  label: string;
}) {
  return (
    <Box
      sx={{
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'center',
        height: '100%',
        lineHeight: 1.3,
      }}
    >
      <Typography variant="body2" noWrap>
        {name}
      </Typography>
      <Typography
        variant="caption"
        color="text.secondary"
        noWrap
        title={title}
        sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}
      >
        {icon}
        {prefix}{' '}
        <Box
          component={Link}
          href={href}
          onClick={event => event.stopPropagation()}
          sx={{ color: 'inherit' }}
        >
          {label}
        </Box>
      </Typography>
    </Box>
  );
}
