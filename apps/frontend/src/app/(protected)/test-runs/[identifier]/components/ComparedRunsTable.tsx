'use client';

import React from 'react';
import {
  Box,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { visuallyHidden } from '@mui/utils';
import ModelLabel from '@/components/common/ModelLabel';
import { useCurrency } from '@/contexts/CurrencyContext';
import { formatDate } from '@/utils/date';
import {
  formatTokenCount,
  isCostKnown,
  NO_COST_DATA,
} from '@/utils/trace-utils';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';

export interface ComparedRun {
  created_at?: string;
  /** From 0 to 100; null when nothing was judged. */
  passRate: number | null;
  /** Null until the numbers arrive. */
  usage: TraceMetricsResponse | null;
  experiment?: React.ReactNode;
}

/** How much more or less the current run has, green when that is the better direction. */
function Change({
  delta,
  lessIsBetter = false,
  children,
}: {
  delta: number;
  lessIsBetter?: boolean;
  children: string;
}) {
  const better = lessIsBetter ? delta < 0 : delta > 0;
  return (
    <Box
      component="span"
      sx={{ fontWeight: 700, color: better ? 'success.main' : 'error.main' }}
    >
      {delta > 0 ? '+' : '−'}
      {children}
    </Box>
  );
}

// Rounded to the six places the backend rounds costs to. Subtracting two equal-looking floats
// leaves noise around 1e-17, which would show as a change of "$0.000000".
const difference = (a: number, b: number) => Number((a - b).toFixed(6));

/**
 * The smallest non-zero of both costs and their difference. Writing all three to its decimals
 * keeps $0.0105 from showing as $0.01 beside a baseline of $0.0098.
 */
function sharedSize(a: number, b: number): number | undefined {
  const sizes = [a, b, difference(a, b)].map(Math.abs).filter(size => size > 0);
  return sizes.length ? Math.min(...sizes) : undefined;
}

const traced = (run: ComparedRun) =>
  run.usage && run.usage.total_traces > 0 ? run.usage : null;

/** The two runs' numbers side by side. A row neither run has data for is left out. */
export default function ComparedRunsTable({
  baseline,
  current,
  note,
}: {
  baseline: ComparedRun;
  current: ComparedRun;
  note?: string;
}) {
  const { format: money } = useCurrency();
  // Half a comparison invites the reader to infer the other half, so usage waits for both.
  const ready = baseline.usage !== null && current.usage !== null;
  const before = ready ? traced(baseline) : null;
  const after = ready ? traced(current) : null;

  const costOf = (usage: TraceMetricsResponse | null) =>
    usage && isCostKnown(usage) ? usage.total_cost_usd : null;
  const [costBefore, costAfter] = [costOf(before), costOf(after)];
  const size =
    costBefore !== null && costAfter !== null
      ? sharedSize(costBefore, costAfter)
      : undefined;
  const costText = (cost: number | null) =>
    cost === null ? NO_COST_DATA : money(cost, size);

  const change = (
    from: number | null | undefined,
    to: number | null | undefined,
    format: (value: number) => string,
    lessIsBetter = true
  ) => {
    if (from == null || to == null) return null;
    const delta = difference(to, from);
    if (delta === 0) return null;
    return (
      <Change delta={delta} lessIsBetter={lessIsBetter}>
        {format(Math.abs(delta))}
      </Change>
    );
  };

  const rate = (value: number | null) =>
    value === null ? '—' : `${Math.round(value)}%`;
  const rounded = (value: number | null) =>
    value === null ? null : Math.round(value);
  const tokens = (usage: TraceMetricsResponse | null) =>
    usage ? formatTokenCount(usage.total_tokens) : '—';
  const models = (usage: TraceMetricsResponse | null) => (
    <ModelLabel
      component="span"
      truncate={false}
      models={usage?.models_used ?? []}
      providers={usage?.providers_used}
      sx={{ fontWeight: 'inherit', color: 'inherit' }}
    />
  );
  const started = (run: ComparedRun) =>
    run.created_at ? formatDate(run.created_at) : '—';

  const rows: {
    label: string;
    shown: boolean;
    cells: React.ReactNode[];
  }[] = [
    {
      label: 'Pass rate',
      shown: true,
      cells: [
        rate(baseline.passRate),
        rate(current.passRate),
        // From the rounded figures, so the change agrees with the two beside it.
        change(
          rounded(baseline.passRate),
          rounded(current.passRate),
          value => `${value} ${value === 1 ? 'point' : 'points'}`,
          false
        ),
      ],
    },
    {
      label: 'Cost',
      shown: costBefore !== null || costAfter !== null,
      cells: [
        costText(costBefore),
        costText(costAfter),
        change(costBefore, costAfter, costText),
      ],
    },
    {
      label: 'Tokens',
      shown: Boolean(before?.total_tokens || after?.total_tokens),
      cells: [
        tokens(before),
        tokens(after),
        change(before?.total_tokens, after?.total_tokens, formatTokenCount),
      ],
    },
    {
      label: 'Model',
      shown: Boolean(before?.models_used?.length || after?.models_used?.length),
      cells: [models(before), models(after), null],
    },
    {
      label: 'Experiment',
      shown: Boolean(baseline.experiment || current.experiment),
      cells: [baseline.experiment ?? '—', current.experiment ?? '—', null],
    },
    {
      label: 'Started',
      shown: Boolean(baseline.created_at || current.created_at),
      cells: [started(baseline), started(current), null],
    },
  ];

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
      <Box sx={{ overflowX: 'auto' }}>
        <Table size="small" aria-label="The two runs">
          <TableHead>
            <TableRow>
              <TableCell>
                <Box component="span" sx={visuallyHidden}>
                  Figure
                </Box>
              </TableCell>
              <TableCell>Baseline</TableCell>
              <TableCell>Current</TableCell>
              <TableCell>Change</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows
              .filter(row => row.shown)
              .map(({ label, cells: [then, now, delta] }) => (
                <TableRow key={label}>
                  <TableCell component="th" scope="row">
                    {label}
                  </TableCell>
                  <TableCell>{then}</TableCell>
                  <TableCell>{now}</TableCell>
                  <TableCell>{delta}</TableCell>
                </TableRow>
              ))}
          </TableBody>
        </Table>
      </Box>
      {note && (
        <Typography variant="body2" color="text.secondary">
          {note}
        </Typography>
      )}
    </Box>
  );
}
