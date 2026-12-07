'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  Box,
  Button,
  Chip,
  FormControl,
  InputLabel,
  Link as MuiLink,
  MenuItem,
  Select,
  Stack,
  Typography,
} from '@mui/material';
import { SESSION_ITEM_PATH } from '@/constants/dev-sessions';
import { SectionCard } from '@/components/common/SectionCard';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import PlayCircleOutlineIcon from '@mui/icons-material/PlayCircleOutline';
import { CheckCircleIcon } from '@/components/icons';
import TraceDrawer from '@/app/(protected)/traces/components/TraceDrawer';
import type {
  FailureGroup,
  FailureSample,
  SessionRun,
} from '@/utils/api-client/interfaces/dev-session';
import { plural } from '../../components/session-format';

function groupTitle(group: FailureGroup): string {
  if (group.kind)
    return `The agent errored${group.on ? ` in ${group.on}` : ''}`;
  return group.on ? `${group.metric} on ${group.on}` : (group.metric ?? '');
}

function FailureGroupCard({
  group,
  onOpenTrace,
}: {
  group: FailureGroup;
  onOpenTrace: (sample: FailureSample) => void;
}) {
  return (
    <SectionCard
      title={groupTitle(group)}
      subtitle={`${plural(group.count, 'failure', 'failures')} in ${plural(group.tests, 'conversation', 'conversations')}`}
    >
      <Stack spacing={1.5}>
        {group.what && <Typography variant="body1">{group.what}</Typography>}
        <Stack direction="row" spacing={1} useFlexGap flexWrap="wrap">
          {group.where && (
            <Chip
              size="small"
              variant="outlined"
              label={`In the code at ${group.where}`}
            />
          )}
          {group.error && (
            <Chip
              size="small"
              color="error"
              variant="outlined"
              label={group.error}
            />
          )}
        </Stack>
        <Box>
          <Typography variant="subtitle2" component="p" sx={{ mb: 0.5 }}>
            Conversations where it happened
          </Typography>
          <Stack spacing={0.5}>
            {(group.samples ?? []).map(sample => (
              <Stack
                key={`${sample.trace_id}-${sample.span_id}-${sample.repeat}`}
                direction="row"
                spacing={1}
                alignItems="center"
              >
                <Typography variant="body2" sx={{ flex: 1, minWidth: 0 }}>
                  {sample.test ?? 'A conversation'}
                  {sample.repeat > 0 ? ` (play ${sample.repeat + 1})` : ''}
                </Typography>
                {sample.trace_id && (
                  <Button size="small" onClick={() => onOpenTrace(sample)}>
                    Show the failing step
                  </Button>
                )}
              </Stack>
            ))}
          </Stack>
        </Box>
        <Typography variant="caption" color="text.secondary">
          Group {group.key}. The coding agent names it by this key, which stays
          the same from run to run.
        </Typography>
      </Stack>
    </SectionCard>
  );
}

/** One run's failures, grouped by cause, each opening the failing step. */
export default function SessionFailuresTab({
  runs,
  projectId,
  initialRunId,
}: {
  runs: SessionRun[];
  projectId: string;
  initialRunId: string | null;
}) {
  const finished = runs
    .map((run, index) => ({ run, number: index + 1 }))
    .filter(({ run }) => run.failures !== undefined);
  const fallback = finished[finished.length - 1]?.run.run.id ?? '';
  const [runId, setRunId] = React.useState(
    finished.some(({ run }) => run.run.id === initialRunId)
      ? (initialRunId as string)
      : fallback
  );
  const [trace, setTrace] = React.useState<FailureSample | null>(null);

  if (finished.length === 0) {
    return (
      <SectionCard>
        <SectionEmptyState
          icon={PlayCircleOutlineIcon}
          title="No finished run yet"
          description="Failures show here, grouped by cause, once a run finishes."
          inset={false}
        />
      </SectionCard>
    );
  }
  const selected =
    finished.find(({ run }) => run.run.id === runId) ??
    finished[finished.length - 1];
  const groups = selected.run.failures ?? [];
  const hidden = (selected.run.failure_groups ?? 0) - groups.length;
  const unjudged = selected.run.not_judged_samples ?? { count: 0, samples: [] };

  return (
    <>
      <FormControl size="small" sx={{ mb: 3, minWidth: 240 }}>
        <InputLabel id="session-failures-run">Run</InputLabel>
        <Select
          labelId="session-failures-run"
          label="Run"
          value={selected.run.run.id}
          onChange={event => setRunId(event.target.value)}
        >
          {finished.map(({ run, number }) => (
            <MenuItem key={run.run.id} value={run.run.id}>
              Run {number}: {run.verdict}
            </MenuItem>
          ))}
        </Select>
      </FormControl>

      {groups.length === 0 && unjudged.count === 0 && (
        <SectionCard>
          <SectionEmptyState
            icon={CheckCircleIcon}
            title="Nothing failed"
            description="Every conversation passed every check in this run."
            inset={false}
          />
        </SectionCard>
      )}
      {groups.map(group => (
        <FailureGroupCard
          key={group.key}
          group={group}
          onOpenTrace={setTrace}
        />
      ))}
      {unjudged.count > 0 && (
        <SectionCard
          title={`${plural(unjudged.count, 'conversation was', 'conversations were')} not judged`}
          subtitle={`${groups.length === 0 ? 'No check failed, but these' : 'These'} did not pass either, because no check gave them a verdict.`}
        >
          <Stack spacing={0.5}>
            {unjudged.samples.map(sample => (
              <Stack
                key={`${sample.trace_id}-${sample.test}-${sample.repeat}`}
                direction="row"
                spacing={1}
                alignItems="center"
              >
                <Box sx={{ flex: 1, minWidth: 0 }}>
                  <Typography variant="body2">
                    {sample.test ?? 'A conversation'}
                    {sample.repeat > 0 ? ` (play ${sample.repeat + 1})` : ''}
                  </Typography>
                  {sample.reason && (
                    <Typography variant="caption" color="text.secondary">
                      {sample.reason}
                    </Typography>
                  )}
                </Box>
                {sample.trace_id && (
                  <Button size="small" onClick={() => setTrace(sample)}>
                    Show the conversation
                  </Button>
                )}
              </Stack>
            ))}
          </Stack>
          <Typography variant="body2" sx={{ mt: 1.5 }}>
            <MuiLink
              component={Link}
              href={`${SESSION_ITEM_PATH.TestRun}/${selected.run.run.id}`}
            >
              {unjudged.count > unjudged.samples.length
                ? `See all ${unjudged.count} on run ${selected.number}`
                : `Open run ${selected.number}`}
            </MuiLink>
          </Typography>
        </SectionCard>
      )}
      {hidden > 0 && (
        <Typography variant="body2" color="text.secondary">
          {plural(hidden, 'smaller group is', 'smaller groups are')} on the run
          page.
        </Typography>
      )}

      <TraceDrawer
        open={trace !== null}
        onClose={() => setTrace(null)}
        traceId={trace?.trace_id ?? null}
        projectId={projectId}
        initialSpanId={trace?.span_id}
      />
    </>
  );
}
