'use client';

import { Box, Link as MuiLink, Stack, Typography } from '@mui/material';
import Link from 'next/link';
import LiveText from '@/app/(protected)/test-runs/[identifier]/components/summary/LiveText';
import RunClockProvider from '@/app/(protected)/test-runs/[identifier]/components/summary/RunClockProvider';
import VerdictStrip from '@/app/(protected)/test-runs/[identifier]/components/summary/VerdictStrip';
import { GEOMETRY } from '@/app/(protected)/test-runs/[identifier]/components/summary/summary-tokens';
import { describeStrip } from '@/app/(protected)/test-runs/[identifier]/components/summary/verdict-strip-render';
import type { CellState } from '@/app/(protected)/test-runs/[identifier]/components/summary/verdict-model';
import { SectionCard } from '@/components/common/SectionCard';
import type { TestRunBatchDetail } from '@/utils/api-client/interfaces/test-run-batch';
import {
  useBatchProgress,
  type BatchRunProgress,
} from '../hooks/useBatchProgress';

/** Tests that have reached an outcome, which is what the counter reports. */
const settledCount = (cells: CellState[]) =>
  cells.filter(
    cell => cell !== 'pending' && cell !== 'generating' && cell !== 'evaluating'
  ).length;

function RunRow({ run }: { run: BatchRunProgress }) {
  return (
    <Box
      sx={{
        display: 'grid',
        gridTemplateColumns: theme =>
          `${theme.spacing(22)} 1fr ${theme.spacing(12)}`,
        gap: 2,
        alignItems: 'center',
      }}
    >
      <MuiLink
        component={Link}
        href={`/test-runs/${run.runId}`}
        variant="body2"
        noWrap
      >
        {run.label}
      </MuiLink>
      <Box sx={{ overflow: 'hidden' }}>
        <VerdictStrip
          cellsAt={run.cellsAt}
          dataVersion={run.dataVersion}
          height={GEOMETRY.stripHeight}
          ariaLabel={describeStrip(run.label, run.cellsAt(Infinity))}
        />
      </Box>
      <Typography
        variant="caption"
        color="text.secondary"
        align="right"
        sx={{ fontVariantNumeric: 'tabular-nums' }}
      >
        <LiveText
          render={frame =>
            `${settledCount(run.cellsAt(frame.t))}/${run.total} done`
          }
        />
      </Typography>
    </Box>
  );
}

/**
 * One strip per run, on a single clock, so a batch shows its tests landing
 * the way a single run's page does.
 */
export default function BatchProgress({
  batch,
}: {
  batch: TestRunBatchDetail;
}) {
  const { runs, active, serverElapsed, runDuration, isLoading } =
    useBatchProgress(batch);

  // The clock reads its starting point once, when the provider mounts, so it
  // must not mount before the grids say whether the batch is still going --
  // an already-finished batch would otherwise replay from zero.
  if (isLoading) return null;

  // Nothing to animate until the runs have tests: a batch opened the moment
  // it launched would otherwise show a card of blank bars.
  if (runs.every(run => run.total === 0)) return null;

  return (
    <SectionCard
      title="Progress"
      subtitle="Every test in the batch, one row per test set, as each one resolves."
    >
      <RunClockProvider
        active={active}
        serverElapsed={serverElapsed}
        runDuration={runDuration}
      >
        <Stack spacing={1.5}>
          {runs.map(run => (
            <RunRow key={run.runId} run={run} />
          ))}
        </Stack>
      </RunClockProvider>
    </SectionCard>
  );
}
