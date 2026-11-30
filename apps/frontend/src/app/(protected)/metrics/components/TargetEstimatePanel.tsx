'use client';

import * as React from 'react';
import Box from '@mui/material/Box';
import Paper from '@mui/material/Paper';
import Skeleton from '@mui/material/Skeleton';
import Typography from '@mui/material/Typography';
import type { MetricTargetEstimate } from '@/utils/api-client/interfaces/metric';
import { BORDER_RADIUS } from '@/styles/theme-constants';

/** Shown per this many traces, as the API counts them. */
export const ESTIMATE_TRACES_SCALE = 1000;

const dollars = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
});
// Fractions of a cent keep three significant digits: $0.00213.
const cents = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  maximumSignificantDigits: 3,
});
const usd = {
  format: (value: number) =>
    (value >= 1 || value === 0 ? dollars : cents).format(value),
};
const count = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1 });

interface TargetEstimatePanelProps {
  estimate: MetricTargetEstimate | null | undefined;
  /** The draft changed and the estimate hasn't caught up yet. */
  stale: boolean;
  /** How many traces the estimate is worked out from. */
  traces: number | undefined;
  /** Why there is nothing to estimate yet, or null. */
  blocked: string | null;
}

function plural(value: number, one: string, many: string): string {
  return `${count.format(value)} ${value === 1 ? one : many}`;
}

function Figure({ value, label }: { value: string; label: string }) {
  return (
    <Box
      sx={{
        flex: 1,
        p: 1.5,
        bgcolor: 'action.hover',
        borderRadius: BORDER_RADIUS.sm,
      }}
    >
      <Typography variant="h5" component="p">
        {value}
      </Typography>
      <Typography variant="body2" color="text.secondary">
        {label}
      </Typography>
    </Box>
  );
}

/** The lines under the figures: how the calls and cost were worked out. */
function Workings({ estimate }: { estimate: MetricTargetEstimate }) {
  const lines: string[] = [
    `${plural(estimate.judged_units_per_trace, 'unit', 'units')} judged per trace, ${plural(
      estimate.model_calls_per_unit ?? 0,
      'model call',
      'model calls'
    )} each.`,
  ];
  if (estimate.input_tokens_per_call !== null) {
    lines.push(
      `About ${plural(estimate.input_tokens_per_call, 'input token', 'input tokens')} and ${plural(
        estimate.output_tokens_per_call ?? 0,
        'output token',
        'output tokens'
      )} per call.`
    );
  }
  if (estimate.model) {
    lines.push(
      estimate.cost_usd_per_trace === null
        ? `${estimate.model} has no listed price, so only calls and tokens are shown.`
        : `Priced as ${estimate.model}, ${usd.format(estimate.cost_usd_per_trace)} per trace.`
    );
  }
  if (estimate.capped_traces > 0) {
    lines.push(
      `${plural(estimate.capped_traces, 'trace has', 'traces have')} more units than a metric judges, so only the first ones count.`
    );
  }
  return (
    <Box
      component="ul"
      sx={{ m: 0, mt: 1.5, pl: 2.5, display: 'grid', gap: 0.5 }}
    >
      {lines.map(line => (
        <Typography key={line} component="li" variant="body2">
          {line}
        </Typography>
      ))}
    </Box>
  );
}

function body(estimate: MetricTargetEstimate) {
  if (estimate.model_calls_per_unit === null) {
    return (
      <Typography variant="body2" color="text.secondary">
        This metric&apos;s model calls can&apos;t be counted ahead of time
        (framework and code metrics), so there is no estimate.{' '}
        {plural(estimate.judged_units_per_trace, 'unit', 'units')} would be
        judged per trace.
      </Typography>
    );
  }
  if (estimate.model_calls_per_unit === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        A rule makes no model calls, so judging costs nothing.{' '}
        {plural(estimate.judged_units_per_trace, 'unit', 'units')} would be
        judged per trace.
      </Typography>
    );
  }
  const perThousand = estimate.cost_usd_per_1000_traces;
  return (
    <>
      <Box sx={{ display: 'flex', gap: 1.5 }}>
        <Figure
          value={count.format(estimate.model_calls_per_trace ?? 0)}
          label="model calls per trace"
        />
        <Figure
          value={perThousand === null ? 'No price' : usd.format(perThousand)}
          label={`per ${count.format(ESTIMATE_TRACES_SCALE)} traces`}
        />
      </Box>
      <Workings estimate={estimate} />
    </>
  );
}

/**
 * What judging the previewed traces with this metric would take: model calls
 * per trace and the cost per 1,000 traces, worked out from the units the
 * target picks and the metric's own prompt. Labelled as an estimate.
 */
export default function TargetEstimatePanel({
  estimate,
  stale,
  traces,
  blocked,
}: TargetEstimatePanelProps) {
  const headingId = React.useId();

  const content = () => {
    if (blocked) {
      return (
        <Typography variant="body2" color="text.secondary">
          {blocked}
        </Typography>
      );
    }
    if (!estimate) {
      return (
        <Box aria-hidden>
          <Skeleton
            variant="rounded"
            sx={{ height: theme => theme.spacing(8) }}
          />
        </Box>
      );
    }
    if (!traces) {
      return (
        <Typography variant="body2" color="text.secondary">
          The estimate appears once the project has traces.
        </Typography>
      );
    }
    return body(estimate);
  };

  return (
    <Paper
      variant="outlined"
      component="section"
      aria-labelledby={headingId}
      aria-busy={stale}
      data-testid="target-estimate"
      sx={{
        p: 2,
        borderRadius: BORDER_RADIUS.md,
        opacity: stale && estimate ? 0.6 : 1,
        transition: theme => theme.transitions.create('opacity'),
      }}
    >
      <Typography id={headingId} variant="subtitle1" component="h3">
        Estimated cost
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        {traces
          ? `An estimate from the same ${plural(traces, 'trace', 'traces')}. Real prompts vary with each unit's text.`
          : "An estimate. Real prompts vary with each unit's text."}
      </Typography>
      {content()}
    </Paper>
  );
}
