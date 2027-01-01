'use client';

import React, { useMemo } from 'react';
import { Box, Chip, Stack, Typography } from '@mui/material';
import TrackChangesIcon from '@mui/icons-material/TrackChanges';
import StatusChip from '@/components/common/StatusChip';
import AnnotationDrawer from '@/components/annotations/AnnotationDrawer';
import {
  automatedStatusOf,
  automatedVerdicts,
  NOT_APPLICABLE_LABEL,
  STATUS_LABEL,
} from '@/constants/outcomes';
import {
  ANNOTATION_ENTITY_TYPES,
  ANNOTATION_TARGET_LABELS,
  type AnnotationTargetType,
} from '@/utils/api-client/interfaces/annotation';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import type { OverrideMarker } from '@/utils/api-client/interfaces/test-results';
import type {
  InferredTarget,
  MentionOption,
} from '@/components/common/MentionTextInput';

interface TraceAnnotationDrawerProps {
  open: boolean;
  onClose: () => void;
  selectedSpan: SpanNode | null;
  onSave: () => Promise<void>;
  initialComment?: string;
  initialStatus?: 'passed' | 'failed';
  mentionableMetrics?: MentionOption[];
  mentionableTurns?: MentionOption[];
}

interface MetricEntry {
  is_successful?: boolean | null;
  score?: number | null;
  reason?: string;
  not_applicable?: boolean;
  error?: string;
  override?: OverrideMarker;
}

function sectionMetrics(section: unknown): Record<string, MetricEntry> {
  return (
    ((section as Record<string, unknown> | undefined)?.metrics as
      | Record<string, MetricEntry>
      | undefined) ?? {}
  );
}

/** Both metric sections flattened, since a mention names a metric not a section. */
function allTraceMetrics(
  traceMetrics: Record<string, unknown> | null | undefined
): Record<string, MetricEntry> {
  if (!traceMetrics) return {};
  const result: Record<string, MetricEntry> = {};
  for (const section of ['turn_metrics', 'conversation_metrics']) {
    Object.assign(result, sectionMetrics(traceMetrics[section]));
  }
  return result;
}

/**
 * Annotating a trace span, with the automated verdict for whatever the comment
 * targets shown above the picker.
 *
 * Only that context block is trace-specific; the form itself is the shared
 * AnnotationDrawer.
 */
export default function TraceAnnotationDrawer({
  open,
  onClose,
  selectedSpan,
  onSave,
  initialComment,
  initialStatus,
  mentionableMetrics = [],
  mentionableTurns = [],
}: TraceAnnotationDrawerProps) {
  const metrics = useMemo(
    () =>
      allTraceMetrics(
        selectedSpan?.trace_metrics as Record<string, unknown> | undefined
      ),
    [selectedSpan]
  );

  const verdicts = automatedVerdicts(metrics);
  const passedCount = verdicts.filter(Boolean).length;
  const hasMetrics = Object.keys(metrics).length > 0;

  /**
   * The automated verdict for one target, which is what an annotation argues
   * with; null when it had nothing to judge.
   */
  const automatedStatusFor = (target: InferredTarget) => {
    let targeted = metrics;
    if (target.type === 'turn') {
      const traceMetrics = selectedSpan?.trace_metrics as
        | Record<string, unknown>
        | undefined;
      targeted = sectionMetrics(traceMetrics?.turn_metrics);
    } else if (target.type === 'metric' && target.reference) {
      const metric = metrics[target.reference];
      targeted = metric ? { [target.reference]: metric } : {};
    }
    return automatedStatusOf(targeted);
  };

  const renderContext = (target: InferredTarget) => {
    const automated = automatedStatusFor(target);
    const label =
      ANNOTATION_TARGET_LABELS[target.type as AnnotationTargetType] ?? 'Trace';

    return (
      <Stack spacing={3}>
        <Box>
          <Typography
            variant="body2"
            gutterBottom
            sx={theme => ({ fontWeight: theme.typography.fontWeightMedium })}
          >
            Annotation Target
          </Typography>
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1 }}>
            <Chip
              icon={<TrackChangesIcon />}
              label={target.reference ? `${label}: ${target.reference}` : label}
              size="small"
              color={
                target.type === 'metric'
                  ? 'secondary'
                  : target.type === 'turn'
                    ? 'info'
                    : 'default'
              }
              variant="outlined"
            />
          </Box>
        </Box>

        <Box>
          <Typography
            variant="body2"
            gutterBottom
            sx={theme => ({ fontWeight: theme.typography.fontWeightMedium })}
          >
            Current Automated Status
          </Typography>
          {!hasMetrics ? (
            <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
              Not evaluated. No metrics ran on this trace.
            </Typography>
          ) : (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 1 }}>
              <StatusChip
                status={automated ?? 'Inconclusive'}
                label={
                  automated ? STATUS_LABEL[automated] : NOT_APPLICABLE_LABEL
                }
                size="small"
                variant="filled"
              />
              {target.type === 'trace' && (
                <Typography variant="body2" color="text.secondary">
                  {passedCount}/{verdicts.length} metrics passed
                </Typography>
              )}
              {target.type === 'metric' && target.reference && (
                <Typography variant="body2" color="text.secondary">
                  {automated
                    ? `Score: ${metrics[target.reference]?.score ?? 'N/A'}`
                    : metrics[target.reference]?.reason}
                </Typography>
              )}
              {target.type === 'turn' && (
                <Typography variant="body2" color="text.secondary">
                  Based on turn metrics ({passedCount}/{verdicts.length} passed)
                </Typography>
              )}
            </Box>
          )}
        </Box>
      </Stack>
    );
  };

  return (
    <AnnotationDrawer
      open={open}
      onClose={onClose}
      entityType={ANNOTATION_ENTITY_TYPES.TRACE}
      entityId={selectedSpan?.id}
      onSaved={onSave}
      initialComment={initialComment}
      initialStatus={initialStatus}
      mentionableMetrics={mentionableMetrics}
      mentionableTurns={mentionableTurns}
      renderContext={renderContext}
    />
  );
}
