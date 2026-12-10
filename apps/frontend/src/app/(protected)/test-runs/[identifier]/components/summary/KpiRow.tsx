'use client';

import React, { useCallback, useMemo } from 'react';
import Link from 'next/link';
import { Box, Grid, LinearProgress, Link as MuiLink } from '@mui/material';
import KpiCard from './KpiCard';
import CostCard from './CostCard';
import VerdictStrip from './VerdictStrip';
import LiveText from './LiveText';
import { deriveRunStatus } from './run-status';
import { formatDuration } from './run-meta';
import { ERROR_CHAR, withMetriclessRows } from './verdict-model';
import {
  aggregateGroupByTest,
  computeGroupRollup,
  type TestTimingMap,
} from './verdict-timeline';
import { describeStrip } from './verdict-strip-render';
import { STRIP_HEIGHTS } from './summary-tokens';
import { useTestRunUsageQueryState } from '../../hooks/useTestRunUsage';
import { hasTracedUsage } from '@/utils/trace-utils';
import type {
  VerdictMatrix,
  TestRunDetail,
} from '@/utils/api-client/interfaces/test-run';

interface KpiRowProps {
  matrix: VerdictMatrix;
  testRun: TestRunDetail;
  isRunning: boolean;
  testIds: string[];
  timings: TestTimingMap;
  onViewFailures?: () => void;
}

export default function KpiRow({
  matrix,
  testRun,
  isRunning,
  testIds,
  timings,
  onViewFailures,
}: KpiRowProps) {
  const { kpis } = matrix;
  const {
    usage,
    isLoading: usageLoading,
    isError: usageError,
    isSuccess: usageLoaded,
  } = useTestRunUsageQueryState(testRun.id, isRunning);
  const configAttributes = testRun.test_configuration?.attributes as
    | Record<string, unknown>
    | undefined;
  const isRescore = configAttributes?.is_rescore === true;
  const referenceTestRunId =
    typeof configAttributes?.reference_test_run_id === 'string'
      ? configAttributes.reference_test_run_id
      : undefined;

  const durationDisplay = useMemo(() => {
    if (isRunning) return undefined;
    const { duration } = deriveRunStatus(testRun);
    return duration !== null
      ? `Ran for ${formatDuration(duration)}`
      : undefined;
  }, [testRun, isRunning]);

  // Run-wide per-test roll-up (same aggregation as a requirement group's,
  // just scoped to every row instead of one requirement's) -- this is what
  // the Pass Rate card's sparkline and "N of M tests" subtitle are built
  // from, distinct from kpis.pass_rate, which is a per-verdict rate.
  const rollupRows = useMemo(
    () => withMetriclessRows(matrix.requirements, matrix.rows),
    [matrix.requirements, matrix.rows]
  );

  const runRollup = useMemo(
    () => aggregateGroupByTest(rollupRows, testIds, timings, Infinity),
    [rollupRows, testIds, timings]
  );

  const sparklineAt = useCallback(
    (t: number) => computeGroupRollup(rollupRows, testIds, timings, t),
    [rollupRows, testIds, timings]
  );

  // Counted at the moment the strip is drawing, not at the end of the run:
  // pinned to the final tally it read "12 of 12 tests" over a sparkline that
  // was visibly still filling.
  const passedAt = useCallback(
    (t: number) => aggregateGroupByTest(rollupRows, testIds, timings, t).passed,
    [rollupRows, testIds, timings]
  );

  const passRateStripAriaLabel = useMemo(
    () => describeStrip('Pass rate', runRollup.rollup),
    [runRollup.rollup]
  );

  const passRateDisplay =
    kpis.pass_rate !== null ? (kpis.pass_rate * 100).toFixed(1) : '--';

  const testsProgress =
    kpis.tests_total > 0 ? (kpis.tests_executed / kpis.tests_total) * 100 : 0;

  // Failures used to be its own card; folded in here so failing runs don't
  // need two cards to tell "how many verdicts" and "how many of them failed".
  // A failure is the more urgent fact, so it takes over the card's headline
  // number when there is one -- verdicts resolved/planned drops to the
  // subtitle instead of the other way around.
  const failedMetricCount = useMemo(
    () =>
      new Set(matrix.rows.filter(r => r.failed > 0).map(r => r.metric_key))
        .size,
    [matrix.rows]
  );

  // kpis.failures counts errored tests too; say so, or a failure with no
  // failing verdict behind it reads as a contradiction.
  const erroredTestCount = useMemo(
    () => [...matrix.test_status].filter(c => c === ERROR_CHAR).length,
    [matrix.test_status]
  );

  const hasFailures = kpis.failures > 0;

  const verdictsSubtitle = hasFailures
    ? `${kpis.verdicts_resolved} of ${kpis.verdicts_planned} verdicts` +
      (failedMetricCount > 0
        ? ` · ${failedMetricCount} metric${failedMetricCount === 1 ? '' : 's'} affected`
        : '') +
      (erroredTestCount > 0
        ? ` · ${erroredTestCount} error${erroredTestCount === 1 ? '' : 's'}`
        : '')
    : undefined;

  return (
    <Box sx={{ mb: 4 }}>
      <Grid container spacing={3}>
        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Pass rate"
            value={passRateDisplay}
            valueSuffix={kpis.pass_rate !== null ? '%' : undefined}
            subtitle={
              runRollup.total > 0 ? (
                <LiveText
                  render={frame =>
                    `${passedAt(frame.t)} of ${runRollup.total} tests`
                  }
                />
              ) : undefined
            }
            visual={
              runRollup.total > 0 ? (
                <Box sx={{ mt: 1.5 }}>
                  <VerdictStrip
                    cellsAt={sparklineAt}
                    dataVersion={matrix.version}
                    height={STRIP_HEIGHTS.shape}
                    ariaLabel={passRateStripAriaLabel}
                  />
                </Box>
              ) : undefined
            }
          />
        </Grid>

        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title="Tests executed"
            value={kpis.tests_executed}
            valueSuffix={`/ ${kpis.tests_total}`}
            subtitle={durationDisplay}
            visual={
              kpis.tests_total > 0 ? (
                <LinearProgress
                  variant="determinate"
                  value={testsProgress}
                  aria-label="Tests executed"
                  sx={{ mt: 1.5, borderRadius: 1 }}
                />
              ) : undefined
            }
          />
        </Grid>

        <Grid size={{ xs: 12, sm: 6, md: 3 }}>
          <KpiCard
            title={hasFailures ? 'Failures' : 'Verdicts'}
            value={hasFailures ? kpis.failures : kpis.verdicts_resolved}
            valueSuffix={
              hasFailures
                ? `/ ${kpis.tests_total}`
                : `/ ${kpis.verdicts_planned}`
            }
            valueColor={hasFailures ? 'error.main' : undefined}
            subtitle={verdictsSubtitle}
            infoTooltip={
              hasFailures
                ? 'Tests that failed a verdict or errored. Click to view them.'
                : 'Each test/metric pair produces one verdict. Shows verdicts resolved out of the total planned for this run.'
            }
            onClick={hasFailures ? onViewFailures : undefined}
          />
        </Grid>

        {/* Held back until the numbers arrive rather than shown as zeros, the
            same way the rollup tiles on the Traces page behave, and held back
            entirely for a run that traced nothing. */}
        {(usage && hasTracedUsage(usage)) || isRescore ? (
          <Grid size={{ xs: 12, sm: 6, md: 3 }}>
            {usage && hasTracedUsage(usage) ? (
              <CostCard
                usage={usage}
                referenceTestRunId={isRescore ? referenceTestRunId : undefined}
              />
            ) : (
              <KpiCard
                title="Cost"
                value={
                  usageLoading
                    ? 'Loading cost data'
                    : usageError
                      ? 'Cost data unavailable'
                      : usageLoaded
                        ? 'No endpoint cost'
                        : 'Cost data unavailable'
                }
                valueVariant="body1"
                subtitle={
                  usageLoaded && !usageLoading && !usageError ? (
                    <>
                      Outputs reused from{' '}
                      {referenceTestRunId ? (
                        <MuiLink
                          component={Link}
                          href={`/test-runs/${referenceTestRunId}`}
                          underline="hover"
                        >
                          reference run
                        </MuiLink>
                      ) : (
                        'a previous run'
                      )}
                      . No endpoint calls were made.
                    </>
                  ) : usageLoading ? (
                    'Checking usage information.'
                  ) : (
                    'Usage information could not be confirmed.'
                  )
                }
                infoTooltip="This rescore reuses outputs from a previous test run. Cost information is shown when usage data is available."
              />
            )}
          </Grid>
        ) : null}
      </Grid>
    </Box>
  );
}
