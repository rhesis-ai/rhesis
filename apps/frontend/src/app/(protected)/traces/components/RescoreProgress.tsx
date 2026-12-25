'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import Typography from '@mui/material/Typography';
import VerdictStrip from '@/app/(protected)/test-runs/[identifier]/components/summary/VerdictStrip';
import RunClockProvider from '@/app/(protected)/test-runs/[identifier]/components/summary/RunClockProvider';
import {
  describeRescoreStrip,
  describeUnjudged,
  rescoreCells,
  type MetricProgress,
} from './rescore-strip';
import type { RescoredMetric } from '@/utils/api-client/interfaces/trace-rescore';

/** Traces the worker judges at once; mirrors `RESCORE_CONCURRENCY` in the backend. */
export const RESCORE_CONCURRENCY = 5;

interface RescoreProgressProps {
  /** Traces the re-score covers. */
  total: number;
  /** Traces finished with, judged or failed. */
  done: number;
  metrics: RescoredMetric[];
  /** Each metric's results so far, by metric name. */
  counts: Record<string, MetricProgress>;
  running: boolean;
}

/** One strip per metric, on the run clock, as a test run's summary draws them. */
export default function RescoreProgress({
  total,
  done,
  metrics,
  counts,
  running,
}: RescoreProgressProps) {
  const version = done;
  return (
    <Box
      role="status"
      sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}
    >
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}>
        <Typography variant="body1">
          Finished {done} of {total}
        </Typography>
        {running && (
          <Typography variant="body2" color="text.secondary">
            {RESCORE_CONCURRENCY} at a time
          </Typography>
        )}
      </Box>

      <RunClockProvider active={running}>
        {metrics.map(metric => {
          const progress = counts[metric.name] ?? {
            name: metric.name,
            passed: 0,
            failed: 0,
            error: 0,
            notApplicable: 0,
            noVerdict: 0,
          };
          const cells = rescoreCells(
            total,
            progress,
            running ? RESCORE_CONCURRENCY : 0
          );
          return (
            <Box key={metric.id}>
              <Box
                sx={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  gap: 1,
                }}
              >
                <Typography variant="body2">{metric.name}</Typography>
                <Typography variant="body2" color="text.secondary">
                  {progress.passed + progress.failed} judged
                  {describeUnjudged(progress)}
                </Typography>
              </Box>
              <VerdictStrip
                cellsAt={() => cells}
                dataVersion={version}
                ariaLabel={describeRescoreStrip(total, progress)}
              />
            </Box>
          );
        })}
      </RunClockProvider>
    </Box>
  );
}
