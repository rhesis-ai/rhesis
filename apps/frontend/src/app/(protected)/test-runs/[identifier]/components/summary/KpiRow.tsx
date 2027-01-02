'use client';

import React, { useCallback, useMemo } from 'react';
import {
  Box,
  Grid,
  IconButton,
  LinearProgress,
  Link,
  Tooltip,
} from '@mui/material';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';
import KpiCard from './KpiCard';
import CostCard from './CostCard';
import VerdictStrip from './VerdictStrip';
import LiveText from './LiveText';
import { deriveRunStatus } from './run-status';
import { formatDuration } from './run-meta';
import {
  ERROR_CHAR,
  FAILED_CHAR,
  PASSED_CHAR,
  withMetriclessRows,
} from './verdict-model';
import {
  aggregateGroupByTest,
  computeGroupRollup,
  type TestTimingMap,
} from './verdict-timeline';
import { describeStrip } from './verdict-strip-render';
import { INLINE_ICON_SIZE, STRIP_HEIGHTS } from './summary-tokens';
import { useTestRunUsageQueryState } from '../../hooks/useTestRunUsage';
import { hasTracedUsage } from '@/utils/trace-utils';
import { percentRange, wilsonInterval } from '@/utils/wilson-interval';
import type {
  VerdictMatrix,
  TestRunDetail,
} from '@/utils/api-client/interfaces/test-run';

/** Narrow to a plain object so invalid values fall through to the next source. */
function asRecord(value: unknown): Record<string, unknown> | undefined {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

const PASS_RATE_DOC_URL = 'https://docs.rhesis.ai/docs/test-runs#pass-rate';
const CONFIDENCE_HINT =
  'The true pass rate on tests like these is probably in this range (a 95% confidence interval). More tests make it narrower; more trials of the same tests do not. Click to read more.';

interface KpiRowProps {
  matrix: VerdictMatrix;
  testRun: TestRunDetail;
  isRunning: boolean;
  testIds: string[];
  timings: TestTimingMap;
  onViewFailures?: () => void;
  onViewMixed?: () => void;
}

export default function KpiRow({
  matrix,
  testRun,
  isRunning,
  testIds,
  timings,
  onViewFailures,
  onViewMixed,
}: KpiRowProps) {
  const { kpis } = matrix;
  const { usage, isSuccess: usageLoaded } = useTestRunUsageQueryState(
    testRun.id,
    isRunning
  );
  const runConfigAttributes = asRecord(testRun.attributes?.run_config);
  const testConfigurationAttributes = asRecord(
    testRun.test_configuration?.attributes
  );
  const isRescore =
    (runConfigAttributes?.is_rescore ??
      testConfigurationAttributes?.is_rescore) === true;
  const referenceTestRunId =
    typeof runConfigAttributes?.reference_test_run_id === 'string'
      ? runConfigAttributes.reference_test_run_id
      : typeof testConfigurationAttributes?.reference_test_run_id === 'string'
        ? testConfigurationAttributes.reference_test_run_id
        : undefined;

  const durationDisplay = useMemo(() => {
    if (isRunning) return undefined;
    const { duration } = deriveRunStatus(testRun);
    return duration !== null ? formatDuration(duration) : undefined;
  }, [testRun, isRunning]);

  // Run-wide per-test roll-up (same aggregation as a requirement group's,
  // just scoped to every row instead of one requirement's) -- this is what
  // the Pass Rate card's sparkline and its live count are built from.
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

  // Counted from each test's own outcome, as the server's pass rate is: a
  // reviewer can change that without changing any metric's verdict.
  const finalCounts = useMemo(() => {
    const count = (chars: string) =>
      [...matrix.test_status].filter(c => chars.includes(c)).length;
    const passed = count(PASSED_CHAR);
    const judged = passed + count(FAILED_CHAR + ERROR_CHAR);
    return { passed, judged, total: matrix.test_status.length };
  }, [matrix.test_status]);
  const passRateInterval = isRunning
    ? null
    : wilsonInterval(finalCounts.passed, finalCounts.judged);
  const judgedTests =
    finalCounts.judged < finalCounts.total ? 'judged tests' : 'tests';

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

  const mixedTests = kpis.mixed_tests ?? 0;
  const trials = testRun.attributes?.trials ?? 1;
  // Short enough to stay on one line in the narrowest card.
  const executedLine =
    trials > 1
      ? [`${trials} trials each`, durationDisplay].filter(Boolean).join(' · ')
      : durationDisplay && `Ran for ${durationDisplay}`;
  const executedSubtitle =
    !isRunning && mixedTests > 0 ? (
      <>
        {executedLine}
        <br />
        <Link
          component="button"
          type="button"
          variant="body2"
          onClick={onViewMixed}
          sx={{ verticalAlign: 'baseline' }}
        >
          {`${mixedTests} ${mixedTests === 1 ? 'test' : 'tests'} had mixed trials`}
        </Link>
      </>
    ) : (
      executedLine
    );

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
                passRateInterval ? (
                  <>
                    {`${finalCounts.passed} of ${finalCounts.judged} ${judgedTests}`}
                    <br />
                    {`Confidence ${percentRange(passRateInterval)}`}
                    <Tooltip title={CONFIDENCE_HINT} describeChild arrow>
                      <IconButton
                        component="a"
                        href={PASS_RATE_DOC_URL}
                        target="_blank"
                        rel="noopener noreferrer"
                        aria-label="About the confidence range"
                        // Room to tap without making the line taller.
                        sx={{ p: 1, my: -1, ml: -0.5, verticalAlign: 'middle' }}
                      >
                        <InfoOutlinedIcon sx={{ fontSize: INLINE_ICON_SIZE }} />
                      </IconButton>
                    </Tooltip>
                  </>
                ) : !isRunning &&
                  finalCounts.judged === 0 &&
                  runRollup.passed === 0 ? (
                  'No judged tests'
                ) : (
                  <LiveText
                    render={frame =>
                      `${passedAt(frame.t)} of ${runRollup.total} tests`
                    }
                  />
                )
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
            subtitle={executedSubtitle}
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

        {/* Cost is shown once usage is available, or after a successful
            usage response confirms that a rescore made no endpoint calls. */}
        {(usage && hasTracedUsage(usage)) || (isRescore && usageLoaded) ? (
          <Grid size={{ xs: 12, sm: 6, md: 3 }}>
            <CostCard
              usage={usage}
              referenceTestRunId={isRescore ? referenceTestRunId : undefined}
            />
          </Grid>
        ) : null}
      </Grid>
    </Box>
  );
}
