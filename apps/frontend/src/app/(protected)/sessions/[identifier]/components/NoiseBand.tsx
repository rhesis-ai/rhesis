'use client';

import * as React from 'react';
import { Box } from '@mui/material';
import type { Theme } from '@mui/material/styles';
import { COMPARISON_VERDICT } from '@/constants/dev-sessions';
import type { ComparedMetric } from '@/utils/api-client/interfaces/dev-session';
import { metricSentence } from '../../components/session-format';

// Drawing units: the width covers a change of -100 to +100 points.
const WIDTH = 200;
const HEIGHT = 24;
const MID = WIDTH / 2;
const DOT = 5;

function markColor(theme: Theme, verdict: string): string {
  if (verdict === COMPARISON_VERDICT.BETTER) return theme.palette.success.main;
  if (verdict === COMPARISON_VERDICT.WORSE) return theme.palette.error.main;
  return theme.palette.greyscale.title;
}

const x = (share: number) => MID + Math.max(-1, Math.min(1, share)) * MID;

/**
 * One check's change drawn against its noise band: the shaded band is how far
 * unchanged code moves, the dot is how far this change moved. The sentence is
 * the image's name, so a screen reader hears the same thing.
 */
export default function NoiseBand({ metric }: { metric: ComparedMetric }) {
  const left = x(-metric.noise);
  return (
    <Box
      component="svg"
      role="img"
      aria-label={metricSentence(metric)}
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      sx={{ width: '100%', maxWidth: 360, height: 'auto', display: 'block' }}
    >
      <Box
        component="rect"
        x={left}
        y={4}
        width={x(metric.noise) - left}
        height={HEIGHT - 8}
        sx={{ fill: theme => theme.palette.greyscale.border }}
      />
      <Box
        component="line"
        x1={MID}
        x2={MID}
        y1={0}
        y2={HEIGHT}
        sx={{ stroke: theme => theme.palette.greyscale.subtitle }}
      />
      <Box
        component="circle"
        cx={x(metric.delta)}
        cy={HEIGHT / 2}
        r={DOT}
        sx={{ fill: theme => markColor(theme, metric.verdict) }}
      />
    </Box>
  );
}
