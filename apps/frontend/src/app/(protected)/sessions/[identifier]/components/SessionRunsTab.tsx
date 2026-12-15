'use client';

import * as React from 'react';
import Link from 'next/link';
import {
  Box,
  Button,
  Chip,
  LinearProgress,
  Link as MuiLink,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { visuallyHidden } from '@mui/utils';
import { SectionCard } from '@/components/common/SectionCard';
import SectionEmptyState from '@/components/common/SectionEmptyState';
import PlayCircleOutlineIcon from '@mui/icons-material/PlayCircleOutline';
import {
  RUN_LIVE_STATUSES,
  RUN_ORIGIN_LABEL,
  SESSION_ITEM_PATH,
} from '@/constants/dev-sessions';
import type { SessionRun } from '@/utils/api-client/interfaces/dev-session';
import { formatDate } from '@/utils/date';
import { formatMoney } from '@/utils/money';
import { codeText, minutesText } from '../../components/session-format';

function RunResult({ run }: { run: SessionRun }) {
  if (RUN_LIVE_STATUSES.has(run.run.status)) {
    const done = run.run.done ?? 0;
    const of = run.run.of ?? 0;
    return (
      <Box sx={{ minWidth: 160 }}>
        <Typography variant="body2">
          Running, {done} of {of} conversations done
        </Typography>
        <LinearProgress
          variant={of ? 'determinate' : 'indeterminate'}
          value={of ? (100 * done) / of : undefined}
          aria-label={`${done} of ${of} conversations done`}
        />
      </Box>
    );
  }
  return (
    <Stack spacing={0.5}>
      <Typography variant="body2">{run.verdict}</Typography>
      {(run.metrics ?? []).map(metric => (
        <Typography key={metric.name} variant="caption" color="text.secondary">
          {metric.name}: {metric.passed} of {metric.of} passed
        </Typography>
      ))}
      {(run.effects ?? []).map(effect => (
        <Typography key={effect.probe} variant="caption" color="text.secondary">
          {effect.probe} changed in {effect.tests_changed} conversations
        </Typography>
      ))}
    </Stack>
  );
}

/** The session's runs in order, each with the code it ran on. */
export default function SessionRunsTab({
  runs,
  selectedRunId,
  onShowFailures,
}: {
  runs: SessionRun[];
  selectedRunId: string | null;
  onShowFailures: (runId: string) => void;
}) {
  if (runs.length === 0) {
    return (
      <SectionCard>
        <SectionEmptyState
          icon={PlayCircleOutlineIcon}
          title="No runs yet"
          description="Each time the coding agent runs your agent, the run shows here with the code it ran on."
          inset={false}
        />
      </SectionCard>
    );
  }
  return (
    <SectionCard
      title="Runs"
      subtitle="Each run plays the conversations against your agent as the code was at that moment."
    >
      <TableContainer>
        <Table size="small" aria-label="Runs">
          <TableHead>
            <TableRow>
              <TableCell>Run</TableCell>
              <TableCell>Code</TableCell>
              <TableCell>Result</TableCell>
              <TableCell>Cost and time</TableCell>
              <TableCell>
                <Box component="span" sx={visuallyHidden}>
                  Actions
                </Box>
              </TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {runs.map((run, index) => (
              <TableRow
                key={run.run.id}
                selected={run.run.id === selectedRunId}
                sx={{ verticalAlign: 'top' }}
              >
                <TableCell>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    Run {index + 1}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {formatDate(run.created_at)}
                    {run.test_set ? `, ${run.test_set.name}` : ''}
                  </Typography>
                  {run.run.origin && (
                    <Box sx={{ mt: 0.5 }}>
                      <Chip
                        size="small"
                        variant="outlined"
                        label={
                          RUN_ORIGIN_LABEL[run.run.origin] ?? run.run.origin
                        }
                      />
                    </Box>
                  )}
                </TableCell>
                <TableCell>
                  <Typography variant="body2">
                    {codeText(run.run.code)}
                  </Typography>
                  {(run.run.code?.dirty ?? []).map(path => (
                    <Typography
                      key={path}
                      variant="caption"
                      component="div"
                      color="text.secondary"
                    >
                      {path}
                    </Typography>
                  ))}
                </TableCell>
                <TableCell>
                  <RunResult run={run} />
                  {(run.warnings ?? []).map(warning => (
                    <Typography
                      key={`${warning.code}-${warning.probe ?? ''}`}
                      variant="caption"
                      component="div"
                      color="warning.main"
                    >
                      {warning.probe
                        ? `Probe ${warning.probe} failed: ${warning.error}`
                        : warning.fix}
                    </Typography>
                  ))}
                </TableCell>
                <TableCell>
                  <Typography variant="body2">
                    {run.run.cost_usd != null
                      ? formatMoney(run.run.cost_usd)
                      : '—'}
                  </Typography>
                  {run.run.minutes != null && (
                    <Typography variant="caption" color="text.secondary">
                      {minutesText(run.run.minutes)}, {run.run.tests}{' '}
                      conversations
                      {(run.run.repeats ?? 1) > 1
                        ? `, each played ${run.run.repeats} times`
                        : ''}
                    </Typography>
                  )}
                </TableCell>
                <TableCell>
                  <Stack spacing={0.5} alignItems="flex-start">
                    <MuiLink
                      component={Link}
                      href={`${SESSION_ITEM_PATH.TestRun}/${run.run.id}`}
                      variant="body2"
                    >
                      Open run {index + 1}
                    </MuiLink>
                    {(run.failure_groups ?? 0) > 0 && (
                      <Button
                        size="small"
                        onClick={() => onShowFailures(run.run.id)}
                      >
                        What went wrong
                      </Button>
                    )}
                  </Stack>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </SectionCard>
  );
}
