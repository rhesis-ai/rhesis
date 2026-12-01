'use client';

import * as React from 'react';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import MenuItem from '@mui/material/MenuItem';
import Paper from '@mui/material/Paper';
import TextField from '@mui/material/TextField';
import Skeleton from '@mui/material/Skeleton';
import Typography from '@mui/material/Typography';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { getApiErrorMessage } from '@/utils/error-utils';
import type {
  EndpointTargetAvailability,
  MetricTargetPreview,
  MetricTargetPreviewSample,
} from '@/utils/api-client/interfaces/metric';
import { spanTypeLabel } from '@/constants/span-types';
import { formatDuration, NO_TIMING_LABEL } from '@/utils/format-duration';
import { BORDER_RADIUS } from '@/styles/theme-constants';
import TargetSummaryText from './TargetSummaryText';

/** The span status the preview reports for a failed span: the SDK's `SpanStatus`. */
const ERROR_STATUS = 'error';

interface TargetPreviewPanelProps {
  preview: MetricTargetPreview | undefined;
  /** The draft changed and the preview hasn't caught up yet. */
  stale: boolean;
  loading: boolean;
  error: Error | null;
  /** Why there is nothing to preview yet (an incomplete draft), or null. */
  blocked: string | null;
  /** No project to read traces from. */
  noProject: boolean;
  /** How many latest traces the preview reads. */
  traces: number;
  /** "spans", "turns": what one unit of the target is called. */
  unitNoun: { one: string; many: string };
  /** The project's endpoints, to read one's traces only. */
  endpoints?: EndpointTargetAvailability[];
  /** The endpoint read: null for the whole project, undefined while it is decided. */
  endpointId?: string | null;
  /** The endpoint was picked by the user, not as the busiest for the target. */
  endpointChosen?: boolean;
  onEndpointChange?: (endpointId: string | null) => void;
}

/** The select's value for "the whole project", which a Select can't hold as null. */
const ALL_ENDPOINTS = 'all';

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** A sample's duration, "Reported, no timing" for a reported span, nothing for a whole trace. */
function sampleDuration(sample: MetricTargetPreviewSample): string | null {
  if (sample.reported) return NO_TIMING_LABEL;
  if (sample.duration_ms === null || sample.duration_ms === undefined) {
    return null;
  }
  return formatDuration(sample.duration_ms);
}

/** "46 traces have no matching span; they'll be skipped." */
function skippedText(count: number, unitOne: string): string {
  return count === 1
    ? `1 trace has no matching ${unitOne}; it will be skipped.`
    : `${count} traces have no matching ${unitOne}; they'll be skipped.`;
}

/** What screen readers hear when the counts change. */
export function previewAnnouncement(
  preview: MetricTargetPreview,
  unitNoun: { one: string; many: string }
): string {
  if (preview.traces === 0) return 'Preview: no traces yet.';
  const partial = preview.partial ? ` ${partialText(preview.traces)}` : '';
  if (preview.matching_traces === 0) {
    return `Preview: nothing matches in the last ${plural(preview.traces, 'trace', 'traces')}.${partial}`;
  }
  const skipped = preview.not_applicable_traces
    ? ` ${skippedText(preview.not_applicable_traces, unitNoun.one)}`
    : '';
  return `Preview: ${plural(preview.units, unitNoun.one, unitNoun.many)} in ${plural(
    preview.matching_traces,
    'trace',
    'traces'
  )}.${skipped}${partial}`;
}

function partialText(traces: number): string {
  return `The preview stopped early to stay quick, so these counts cover only the ${plural(
    traces,
    'trace',
    'traces'
  )} it read.`;
}

function PartialNote({ preview }: { preview: MetricTargetPreview }) {
  if (!preview.partial) return null;
  return (
    <Typography
      variant="caption"
      color="text.secondary"
      component="p"
      sx={{ mt: 1 }}
      data-testid="target-preview-partial"
    >
      {partialText(preview.traces)}
    </Typography>
  );
}

function Stat({ value, label }: { value: number; label: string }) {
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

function SampleText({ label, text }: { label: string; text?: string | null }) {
  if (!text) return null;
  return (
    <Box sx={{ display: 'flex', gap: 1 }}>
      <Typography variant="caption" color="text.secondary" sx={{ minWidth: 0 }}>
        {label}
      </Typography>
      <Typography
        variant="caption"
        component="span"
        sx={{
          fontFamily: theme => theme.typography.fontFamilyCode,
          overflow: 'hidden',
          display: '-webkit-box',
          WebkitLineClamp: 3,
          WebkitBoxOrient: 'vertical',
          wordBreak: 'break-word',
        }}
      >
        {text}
      </Typography>
    </Box>
  );
}

function Sample({ sample }: { sample: MetricTargetPreviewSample }) {
  const failed = sample.status === ERROR_STATUS;
  const duration = sampleDuration(sample);
  return (
    <Box
      component="li"
      sx={{
        p: 1.5,
        border: 1,
        borderColor: 'divider',
        borderRadius: BORDER_RADIUS.sm,
        display: 'flex',
        flexDirection: 'column',
        gap: 0.5,
      }}
    >
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 1 }}>
        <Box sx={{ minWidth: 0 }}>
          {sample.kind && (
            <Typography
              variant="caption"
              color="text.secondary"
              component="p"
              data-testid="target-preview-sample-kind"
            >
              {spanTypeLabel(sample.kind)}
            </Typography>
          )}
          <Typography
            variant="body2"
            sx={{
              fontFamily: theme => theme.typography.fontFamilyCode,
              fontWeight: 'medium',
              wordBreak: 'break-all',
            }}
          >
            {sample.name ?? sample.span_id ?? sample.trace_id}
          </Typography>
        </Box>
        {duration && (
          <Typography variant="caption" color="text.secondary">
            {duration}
          </Typography>
        )}
      </Box>
      {failed && (
        <Typography variant="caption" color="error.main">
          Status: error
        </Typography>
      )}
      <SampleText label="in" text={sample.input} />
      <SampleText label="out" text={sample.output} />
    </Box>
  );
}

/**
 * What the draft target picks in the latest traces: how many units in how many
 * traces, how many traces it doesn't apply to, and a few of the units. Says
 * what the endpoint must report when nothing matches.
 */
export default function TargetPreviewPanel({
  preview,
  stale,
  loading,
  error,
  blocked,
  noProject,
  traces,
  unitNoun,
  endpoints,
  endpointId,
  endpointChosen = false,
  onEndpointChange,
}: TargetPreviewPanelProps) {
  const headingId = React.useId();
  const endpointName = endpoints?.find(e => e.endpoint_id === endpointId)?.name;
  const announce = useAnnounce();
  const announced = React.useRef<string | null>(null);

  // Polite, and once per settled result, so typing doesn't flood the reader. An
  // edit clears the last message: the same counts after an edit are news too.
  React.useEffect(() => {
    if (stale) {
      announced.current = null;
      return;
    }
    if (!preview || loading) return;
    const message = previewAnnouncement(preview, unitNoun);
    if (message === announced.current) return;
    announced.current = message;
    announce(message);
  }, [preview, stale, loading, unitNoun, announce]);

  const body = () => {
    if (noProject) {
      return (
        <Typography variant="body2" color="text.secondary">
          No project is selected, so there are no traces to preview.
        </Typography>
      );
    }
    if (blocked) {
      return (
        <Typography variant="body2" color="text.secondary">
          {blocked}
        </Typography>
      );
    }
    if (error) {
      return (
        <Alert severity="error" data-testid="target-preview-error">
          {getApiErrorMessage(error, 'The preview failed.')}
        </Alert>
      );
    }
    if (!preview) {
      return (
        <Box aria-hidden>
          <Skeleton
            variant="rounded"
            sx={{ height: theme => theme.spacing(8) }}
          />
          <Skeleton variant="text" sx={{ mt: 1 }} />
        </Box>
      );
    }
    if (preview.traces === 0) {
      return (
        <Box data-testid="target-preview-no-traces">
          <Typography variant="body2" sx={{ fontWeight: 'medium' }}>
            No traces yet
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Send traces from the endpoint, and this shows what the target picks
            in them.
          </Typography>
        </Box>
      );
    }
    if (preview.matching_traces === 0) {
      return (
        <Box data-testid="target-preview-no-match">
          <Typography variant="body2" sx={{ fontWeight: 'medium' }}>
            Nothing matches in the last{' '}
            {plural(preview.traces, 'trace', 'traces')}
          </Typography>
          <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
            Every one would be not applicable.
            {preview.target_summary ? (
              <>
                {' '}
                For this metric to run, the endpoint must report{' '}
                <TargetSummaryText summary={preview.target_summary} /> in its
                traces. Check the field names against a trace, or send traces
                that carry them.
              </>
            ) : (
              ' Check the field names against a trace, or send traces that carry them.'
            )}
          </Typography>
          <PartialNote preview={preview} />
        </Box>
      );
    }
    return (
      <>
        <Stat
          value={preview.units}
          label={`${preview.units === 1 ? unitNoun.one : unitNoun.many} in ${plural(
            preview.matching_traces,
            'trace',
            'traces'
          )}`}
        />
        {preview.not_applicable_traces > 0 && (
          <Typography
            variant="body2"
            color="text.secondary"
            sx={{ mt: 1 }}
            data-testid="target-preview-skipped"
          >
            {skippedText(preview.not_applicable_traces, unitNoun.one)}
          </Typography>
        )}
        <PartialNote preview={preview} />
        {preview.samples.length > 0 && (
          <Box
            component="ul"
            aria-label="Examples"
            sx={{
              listStyle: 'none',
              p: 0,
              m: 0,
              mt: 2,
              display: 'flex',
              flexDirection: 'column',
              gap: 1,
            }}
          >
            {preview.samples.map(sample => (
              <Sample
                key={`${sample.trace_id}:${sample.span_id ?? ''}`}
                sample={sample}
              />
            ))}
          </Box>
        )}
      </>
    );
  };

  return (
    <Paper
      variant="outlined"
      component="section"
      aria-labelledby={headingId}
      aria-busy={loading || stale}
      data-testid="target-preview"
      sx={{
        p: 2,
        borderRadius: BORDER_RADIUS.md,
        opacity: stale && preview ? 0.6 : 1,
        transition: theme => theme.transitions.create('opacity'),
      }}
    >
      <Typography id={headingId} variant="subtitle1" component="h3">
        Matches in recent traces
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        The last {plural(traces, 'trace', 'traces')} of{' '}
        {endpointName ?? 'this project'}
      </Typography>
      {endpoints && endpoints.length > 0 && onEndpointChange && (
        <TextField
          select
          size="small"
          fullWidth
          label="Traces from"
          // Held while the busiest endpoint for the target is worked out.
          disabled={endpointId === undefined}
          value={endpointId === undefined ? '' : (endpointId ?? ALL_ENDPOINTS)}
          onChange={e =>
            onEndpointChange(
              e.target.value === ALL_ENDPOINTS ? null : e.target.value
            )
          }
          helperText={
            !endpointChosen && endpointId
              ? 'The endpoint with the most matching traces.'
              : undefined
          }
          sx={{ mb: 2 }}
          data-testid="target-preview-endpoint"
        >
          <MenuItem value={ALL_ENDPOINTS}>All endpoints</MenuItem>
          {endpoints.map(e => (
            <MenuItem key={e.endpoint_id} value={e.endpoint_id}>
              {e.name} ({plural(e.traces, 'matching trace', 'matching traces')})
            </MenuItem>
          ))}
        </TextField>
      )}
      {body()}
    </Paper>
  );
}
