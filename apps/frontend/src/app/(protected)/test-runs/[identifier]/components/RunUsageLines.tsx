'use client';

import React from 'react';
import { Box, Typography, useTheme } from '@mui/material';
import ModelLabel from '@/components/common/ModelLabel';
import { useCurrency } from '@/contexts/CurrencyContext';
import {
  formatTokenCount,
  isCostKnown,
  NO_COST_DATA,
} from '@/utils/trace-utils';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';

/** Matches the "Pass rate: 82%" line the comparison cards already use. */
function StatLine({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Typography variant="body2" color="text.secondary">
      {label}:{' '}
      <Box component="span" sx={{ fontWeight: 700, color: 'text.primary' }}>
        {children}
      </Box>
    </Typography>
  );
}

/**
 * How much more or less of something this run used than the baseline.
 *
 * Coloured the opposite way round from the pass-rate delta beside it: for both
 * spend and tokens, less is the improvement.
 */
function Delta({
  current,
  baseline,
  format,
}: {
  current: number;
  baseline: number;
  format: (value: number) => string;
}) {
  const theme = useTheme();
  // Rounded to the six places the backend already rounds costs to, and to the
  // most a money formatter will ever print. Subtracting two equal-looking floats
  // leaves noise around 1e-17, which is not zero and renders as "$0.000000" --
  // a delta claiming a difference too small to write down.
  const delta = Number((current - baseline).toFixed(6));
  if (delta === 0) return null;

  return (
    <Box
      component="span"
      sx={{
        ml: 0.5,
        fontWeight: 700,
        color:
          delta < 0 ? theme.palette.success.main : theme.palette.error.main,
      }}
    >
      ({delta > 0 ? '+' : '−'}
      {format(Math.abs(delta))})
    </Box>
  );
}

/**
 * What a run in the comparison spent, beneath its pass rate.
 *
 * Both cards read the same endpoint through the same hook, so the baseline and
 * the current run cannot describe the same figure differently, and neither can
 * disagree with the Cost card on the run's own summary. The figures are in the
 * organization or personal currency, for the same reason: a comparison in USD
 * beside a summary in EUR reads as two different runs.
 *
 * Renders nothing at all until the numbers arrive. A comparison is about the
 * difference between two runs, and half a comparison invites the reader to
 * infer one.
 */
/**
 * The smallest non-zero of both costs and their difference. Writing all three to its decimals
 * keeps $0.0105 from showing as $0.01 beside a baseline of $0.0098.
 */
function sharedSize(a: number, b: number): number | undefined {
  // Rounded as Delta rounds it, so float noise doesn't ask for six decimals.
  const delta = Number((a - b).toFixed(6));
  const sizes = [a, b, delta].map(Math.abs).filter(size => size > 0);
  return sizes.length ? Math.min(...sizes) : undefined;
}

export default function RunUsageLines({
  usage,
  compareTo,
  pairedWith,
}: {
  usage: TraceMetricsResponse | null;
  /** The other run's usage, when this is the side that shows the delta. */
  compareTo?: TraceMetricsResponse | null;
  /** The other run's usage on the side without the delta, for matching decimals. */
  pairedWith?: TraceMetricsResponse | null;
}) {
  const { format: money } = useCurrency();

  if (!usage || usage.total_traces === 0) return null;

  const costKnown = isCostKnown(usage);
  const models = usage.models_used ?? [];
  // Tokens come off the spans, so a run with traces always has them. Cost has
  // to be priced on both sides before a difference means anything.
  const comparable = compareTo != null && compareTo.total_traces > 0;
  const canCompareCost = comparable && costKnown && isCostKnown(compareTo);
  const other = compareTo ?? pairedWith;
  const size =
    costKnown && other && other.total_traces > 0 && isCostKnown(other)
      ? sharedSize(usage.total_cost_usd, other.total_cost_usd)
      : undefined;
  const cost = (value: number) => money(value, size);

  return (
    <>
      <StatLine label="Cost">
        {costKnown ? cost(usage.total_cost_usd) : NO_COST_DATA}
        {canCompareCost && (
          <Delta
            current={usage.total_cost_usd}
            baseline={compareTo.total_cost_usd}
            format={cost}
          />
        )}
      </StatLine>
      <StatLine label="Tokens">
        {formatTokenCount(usage.total_tokens)}
        {comparable && (
          <Delta
            current={usage.total_tokens}
            baseline={compareTo.total_tokens}
            format={formatTokenCount}
          />
        )}
      </StatLine>
      {models.length > 0 && (
        <StatLine label="Model">
          <ModelLabel
            component="span"
            truncate={false}
            models={models}
            providers={usage.providers_used}
            sx={{ fontWeight: 'inherit', color: 'inherit' }}
          />
        </StatLine>
      )}
    </>
  );
}
