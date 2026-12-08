'use client';

import type React from 'react';
import type { Theme } from '@mui/material/styles';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import Tooltip from '@mui/material/Tooltip';
import ScheduleIcon from '@mui/icons-material/Schedule';
import WorkspacesIcon from '@mui/icons-material/WorkspacesOutlined';
import ReplayIcon from '@mui/icons-material/Replay';
import Link from 'next/link';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { SCHEDULE_TRIGGER, scheduleLink } from '@/constants/test-run-schedules';
import { batchHref } from '@/utils/test-run-batch';
import type { RunRescoreOrigin } from '@/utils/run-rescore';

export interface RunSchedule {
  id: string;
  name?: string;
}

/** The schedule that started this run, if any. */
export function scheduleOf(run: TestRunDetail): RunSchedule | null {
  if (run.attributes?.trigger !== SCHEDULE_TRIGGER.SCHEDULE) return null;
  return run.schedule_id
    ? { id: String(run.schedule_id), name: run.schedule?.name ?? undefined }
    : null;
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
  rescore = null,
}: {
  name: string;
  schedule: RunSchedule | null;
  batch?: RunBatch | null;
  rescore?: RunRescoreOrigin | null;
}) {
  if (rescore) {
    return (
      <WithOrigin
        name={name}
        icon={<ReplayIcon sx={{ fontSize: 'inherit' }} />}
        title={rescore.label}
        href={rescore.href}
      />
    );
  }
  if (batch) {
    return (
      <WithOrigin
        name={name}
        icon={<WorkspacesIcon sx={{ fontSize: 'inherit' }} />}
        title={`In batch: ${batch.label}`}
        href={batchHref(batch.batchId)}
      />
    );
  }
  if (!schedule) return <>{name}</>;
  return (
    <WithOrigin
      name={name}
      icon={<ScheduleIcon sx={{ fontSize: 'inherit' }} />}
      title={
        schedule.name ? `From schedule: ${schedule.name}` : 'From a schedule'
      }
      href={scheduleLink(schedule.id)}
    />
  );
}

const markSx = {
  display: 'inline-flex',
  alignItems: 'center',
  color: 'text.secondary',
  fontSize: (theme: Theme) => theme.typography.body2.fontSize,
  flexShrink: 0,
};

/** The run's name, with a small mark after it for where the run came from.
 *
 * On one line: a second line of caption text pushed every row taller and, at the
 * widths this column actually gets, truncated to the half that says nothing
 * ("In batch: Set…"). The mark is enough to pick batch runs out of the list, and
 * carries the full wording in its tooltip and its accessible name.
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
  /** Where the mark leads; without one it only names the origin. */
  href: string | null;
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
        {href ? (
          <Box
            component={Link}
            href={href}
            aria-label={title}
            onClick={event => event.stopPropagation()}
            sx={{ ...markSx, '&:hover': { color: 'primary.main' } }}
          >
            {icon}
          </Box>
        ) : (
          <Box role="img" aria-label={title} sx={markSx}>
            {icon}
          </Box>
        )}
      </Tooltip>
    </Box>
  );
}
