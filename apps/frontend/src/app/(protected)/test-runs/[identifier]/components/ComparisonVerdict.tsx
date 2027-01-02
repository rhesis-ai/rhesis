'use client';

import React from 'react';
import { Box, Typography } from '@mui/material';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import RemoveCircleOutlineIcon from '@mui/icons-material/RemoveCircleOutline';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import { SkeletonSlot } from '@/components/loading/SkeletonMode';
import { TextPlaceholder } from '@/components/loading/TextPlaceholder';
import type {
  ComparisonVerdictValue,
  ComparedMetric,
  RunComparison,
} from '@/utils/api-client/interfaces/test-run';

type IconColor = 'success' | 'error' | 'action';

const VERDICT_VIEW: Record<
  ComparisonVerdictValue,
  { label: string; Icon: typeof TrendingUpIcon; color: IconColor }
> = {
  better: { label: 'Better', Icon: TrendingUpIcon, color: 'success' },
  worse: { label: 'Worse', Icon: TrendingDownIcon, color: 'error' },
  not_distinguishable: {
    label: 'No clear change',
    Icon: RemoveCircleOutlineIcon,
    color: 'action',
  },
  too_few_tests: {
    label: 'Too few tests to tell',
    Icon: HelpOutlineIcon,
    color: 'action',
  },
};

const percent = (rate: number) => `${Math.round(rate * 100)}%`;
const points = (rate: number) => Math.round(rate * 100);

/** The number behind the verdict: a clear one may be listed after others that didn't move. */
export const mainMetric = ({ metrics, verdict }: RunComparison) =>
  metrics?.find(m => m.verdict === verdict) ?? metrics?.[0];

/** With trials the rates count those, not tests, unlike the pass rate of a run. */
const unitOf = ({ run, baseline }: RunComparison) =>
  Math.max(run?.trials ?? 1, baseline?.trials ?? 1) > 1 ? ' of trials' : '';

/** One sentence on whether the change is bigger than run-to-run noise. */
export function noiseSentence(metric: ComparedMetric): string {
  const band = `the noise band of ±${points(metric.noise)} points`;
  const where =
    metric.verdict === 'better' || metric.verdict === 'worse'
      ? `Outside ${band}`
      : `Within ${band}`;
  return `${where} (p ${metric.p}).`;
}

interface ComparisonVerdictProps {
  /** Null when Rhesis has no verdict for these runs. */
  comparison: RunComparison | null;
}

export const verdictLabel = (comparison: RunComparison) =>
  VERDICT_VIEW[comparison.verdict].label;

/** Rhesis's verdict on the run against the baseline, in a line or two. */
export default function ComparisonVerdict({
  comparison,
}: ComparisonVerdictProps) {
  if (comparison === null) {
    return (
      <Typography variant="body2" color="text.secondary">
        No verdict for these two runs. Rhesis compares finished runs of the same
        test set.
      </Typography>
    );
  }

  const view = VERDICT_VIEW[comparison.verdict];
  const main = mainMetric(comparison);
  const summary = comparison.explanation?.model?.summary;
  const heldOut = comparison.held_out;
  const unit = unitOf(comparison);
  return (
    <Box
      component="section"
      aria-label="Verdict"
      sx={{ display: 'flex', gap: 2, alignItems: 'flex-start' }}
    >
      <Box sx={{ mt: 0.25, display: 'flex' }}>
        <SkeletonSlot variant="circular" sx={{ lineHeight: 0 }}>
          <view.Icon color={view.color} aria-hidden />
        </SkeletonSlot>
      </Box>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
        <Box
          sx={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'baseline',
            columnGap: 1.5,
          }}
        >
          <Typography variant="h6" component="p">
            <TextPlaceholder>{view.label}</TextPlaceholder>
          </Typography>
          {main && (
            <Typography variant="body1" color="text.secondary">
              <TextPlaceholder>
                {`${main.name}: ${percent(main.before)} → ${percent(main.after)}${unit}`}
              </TextPlaceholder>
            </Typography>
          )}
        </Box>
        {summary && (
          <Typography variant="body1">
            <TextPlaceholder>{summary}</TextPlaceholder>
          </Typography>
        )}
        {heldOut && (
          <Typography variant="body2">
            Held-out tests ({heldOut.tests}): {percent(heldOut.before)} →{' '}
            {percent(heldOut.after)}
            {unit}, {VERDICT_VIEW[heldOut.verdict].label}
          </Typography>
        )}
        {comparison.runs_needed && (
          <Typography variant="body2" color="text.secondary">
            {comparison.runs_needed}
          </Typography>
        )}
      </Box>
    </Box>
  );
}
