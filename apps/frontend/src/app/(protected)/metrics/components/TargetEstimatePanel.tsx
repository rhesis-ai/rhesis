'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import IconButton from '@mui/material/IconButton';
import Paper from '@mui/material/Paper';
import Skeleton from '@mui/material/Skeleton';
import Tooltip from '@mui/material/Tooltip';
import Typography from '@mui/material/Typography';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import VisuallyHidden from '@/components/common/VisuallyHidden';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import type { MetricTargetEstimate } from '@/utils/api-client/interfaces/metric';
import { getApiErrorMessage } from '@/utils/error-utils';
import { BORDER_RADIUS } from '@/styles/theme-constants';

/** What the figures count, for anyone wondering which spend this is. */
const ESTIMATE_HELP =
  "What this metric's own judge would spend on model calls for these traces. " +
  "Running the tests, your application's own model calls and any other metric " +
  'in the run are not counted.';

/** Shown per this many traces, as the API counts them. */
export const ESTIMATE_TRACES_SCALE = 1000;
/** Below this, a dollar amount keeps significant digits rather than cents. */
const ONE_CENT = 0.01;

const dollars = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const fractionsOfACent = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  maximumSignificantDigits: 3,
});
const wholeOrTenths = new Intl.NumberFormat('en-US', {
  maximumFractionDigits: 1,
});
const belowOne = new Intl.NumberFormat('en-US', {
  maximumSignificantDigits: 2,
});

/** "$2.10", "$0.50", and "$0.00213" below a cent. */
export function formatUsd(value: number): string {
  return value === 0 || value >= ONE_CENT
    ? dollars.format(value)
    : fractionsOfACent.format(value);
}

/** "2.6", "65", and two significant digits below 1, so 0.02 doesn't read as 0. */
export function formatCount(value: number): string {
  return value > 0 && value < 1
    ? belowOne.format(value)
    : wholeOrTenths.format(value);
}

/** A count with its noun, singular only when it reads as exactly 1. */
export function plural(value: number, one: string, many: string): string {
  const shown = formatCount(value);
  return `${shown} ${shown === '1' ? one : many}`;
}

interface TargetEstimatePanelProps {
  estimate: MetricTargetEstimate | null | undefined;
  /** The draft changed and the estimate hasn't caught up yet. */
  stale: boolean;
  /** How many traces the estimate is worked out from. */
  traces: number | undefined;
  error: Error | null;
  /** Why there is nothing to estimate yet, or null. */
  blocked: string | null;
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

/** Why a cost that should exist isn't shown; null when it is. */
function unpricedReason(estimate: MetricTargetEstimate): string | null {
  if (estimate.cost_usd_per_trace !== null) return null;
  if (estimate.input_tokens_per_call === null) {
    return "Its prompt couldn't be rendered for these units, so it isn't priced.";
  }
  return `${estimate.model} has no listed price, so only calls and tokens are shown.`;
}

function sampleLines(estimate: MetricTargetEstimate): string[] {
  const lines: string[] = [];
  const sampled = estimate.sampled_units;
  if (estimate.not_applicable_units > 0) {
    lines.push(
      `${estimate.not_applicable_units} of ${plural(sampled, 'sampled unit', 'sampled units')} needed no model call, so they count none.`
    );
  }
  if (estimate.failed_units > 0) {
    lines.push(
      `${estimate.failed_units} of ${plural(sampled, 'sampled unit', 'sampled units')} couldn't be rendered. They count as calls.`
    );
  }
  return lines;
}

/** The lines under the figures, saying how the calls and cost were worked out. */
function Workings({ estimate }: { estimate: MetricTargetEstimate }) {
  const lines: string[] = [
    `${plural(estimate.judged_units_per_trace, 'unit', 'units')} judged per trace, ${plural(
      estimate.model_calls_per_unit ?? 0,
      'model call',
      'model calls'
    )} each.`,
    ...sampleLines(estimate),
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
  const reason = unpricedReason(estimate);
  if (reason) {
    lines.push(reason);
  } else if (estimate.model && estimate.cost_usd_per_trace !== null) {
    lines.push(
      `Priced as ${estimate.model}, ${formatUsd(estimate.cost_usd_per_trace)} per trace.`
    );
  }
  if (estimate.capped_traces > 0) {
    lines.push(
      `${plural(estimate.capped_traces, 'trace has', 'traces have')} a turn with more units than a metric judges, so only its first ones count.`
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

function perThousand(estimate: MetricTargetEstimate): string {
  const cost = estimate.cost_usd_per_1000_traces;
  return cost === null ? 'Not priced' : formatUsd(cost);
}

/** What screen readers hear once an estimate settles. */
export function estimateAnnouncement(estimate: MetricTargetEstimate): string {
  if (estimate.model_calls_per_unit === null) {
    return 'Estimated judging cost not known ahead for this metric.';
  }
  return `Estimated judging cost, ${plural(
    estimate.model_calls_per_trace ?? 0,
    'model call',
    'model calls'
  )} per trace and ${perThousand(estimate)} per ${formatCount(ESTIMATE_TRACES_SCALE)} traces.`;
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
  return (
    <>
      <Box sx={{ display: 'flex', gap: 1.5 }}>
        <Figure
          value={formatCount(estimate.model_calls_per_trace ?? 0)}
          label="model calls per trace"
        />
        <Figure
          value={perThousand(estimate)}
          label={`per ${formatCount(ESTIMATE_TRACES_SCALE)} traces`}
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
  error,
  blocked,
}: TargetEstimatePanelProps) {
  const headingId = React.useId();
  const announce = useAnnounce();
  const announced = React.useRef<string | null>(null);

  // Polite, once per settled estimate, as the preview announces its counts.
  React.useEffect(() => {
    if (stale) {
      announced.current = null;
      return;
    }
    if (!estimate || !traces) return;
    const message = estimateAnnouncement(estimate);
    if (message === announced.current) return;
    announced.current = message;
    announce(message);
  }, [estimate, stale, traces, announce]);

  const content = () => {
    if (blocked) {
      return (
        <Typography variant="body2" color="text.secondary">
          {blocked}
        </Typography>
      );
    }
    if (error) {
      return (
        <Alert severity="error" data-testid="target-estimate-error">
          {getApiErrorMessage(error, 'The estimate failed.')}
        </Alert>
      );
    }
    if (!estimate) {
      return (
        <Box role="status">
          <VisuallyHidden component="span">
            Working out the estimate
          </VisuallyHidden>
          <Skeleton
            aria-hidden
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
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
        <Typography id={headingId} variant="subtitle1" component="h3">
          Estimated judging cost
        </Typography>
        <Tooltip title={ESTIMATE_HELP} placement="top" arrow>
          <IconButton size="small" aria-label="What this estimate covers">
            <HelpOutlineIcon
              fontSize="small"
              sx={{ color: 'text.secondary' }}
            />
          </IconButton>
        </Tooltip>
      </Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        {traces
          ? `An estimate from the same ${plural(traces, 'trace', 'traces')}, as production would judge them. Real prompts vary with each unit's text.`
          : "An estimate. Real prompts vary with each unit's text."}
      </Typography>
      {content()}
    </Paper>
  );
}
