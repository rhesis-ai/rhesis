'use client';

import { Box, Grid, LinearProgress } from '@mui/material';
import KpiCard from '@/app/(protected)/test-runs/[identifier]/components/summary/KpiCard';
import type { TestRunBatchSummary } from '@/utils/api-client/interfaces/test-run-batch';
import { judged, rateDelta, totalsRate } from '@/utils/test-run-batch-compare';
import { formatCost } from '@/utils/trace-utils';
import RateDelta from './RateDelta';

interface Props {
  batch: TestRunBatchSummary;
  /** The batch compared with, and how to name it. */
  baseline?: { batch: TestRunBatchSummary; label: string } | null;
}

export default function BatchKpis({ batch, baseline }: Props) {
  const { totals } = batch;
  const rate = totalsRate(totals);
  const delta = baseline
    ? rateDelta(rate, totalsRate(baseline.batch.totals))
    : null;
  const progress =
    batch.run_count > 0 ? (batch.runs_done / batch.run_count) * 100 : 0;

  return (
    <Box sx={{ mb: 4 }}>
      <Grid container spacing={3}>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Pass rate"
            value={rate === null ? '--' : rate.toFixed(1)}
            valueSuffix={rate === null ? undefined : '%'}
            subtitle={
              baseline && delta !== null ? (
                <>
                  <RateDelta delta={delta} /> vs {baseline.label}
                </>
              ) : undefined
            }
            infoTooltip="Of the results that passed, failed or errored, how many passed. An error counts as a failure."
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Passed"
            value={totals.passed}
            valueSuffix={`/ ${judged(totals)}`}
            subtitle={
              `${totals.results} of ${totals.total_tests} results in` +
              (totals.errors > 0
                ? ` · ${totals.errors} error${totals.errors === 1 ? '' : 's'}`
                : '')
            }
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Runs done"
            value={batch.runs_done}
            valueSuffix={`/ ${batch.run_count}`}
            visual={
              batch.run_count > 0 ? (
                <LinearProgress
                  variant="determinate"
                  value={progress}
                  aria-label="Runs done"
                  sx={{ mt: 1.5, borderRadius: 1 }}
                />
              ) : undefined
            }
          />
        </Grid>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard title="Cost" value={formatCost(totals.total_cost_usd)} />
        </Grid>
      </Grid>
    </Box>
  );
}
