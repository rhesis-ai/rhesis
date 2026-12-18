'use client';

import React from 'react';
import {
  Box,
  Chip,
  CircularProgress,
  Tooltip,
  Typography,
} from '@mui/material';
import RateReviewOutlinedIcon from '@mui/icons-material/RateReviewOutlined';
import type { MetricTargetOn } from '@/utils/api-client/interfaces/metric';
import type { MetricResult } from '@/utils/api-client/interfaces/test-results';
import { TEST_RESULT_STATUS_NAMES } from '@/utils/test-result-status';
import { formatMetricTarget } from '@/utils/metric-targets';
import { EXPLORER_COPY } from './explorer-tests';

type ChipColor = 'success' | 'error' | 'warning' | 'default';

const STATUS_COLOR: Record<string, ChipColor> = {
  [TEST_RESULT_STATUS_NAMES.PASSED]: 'success',
  [TEST_RESULT_STATUS_NAMES.FAILED]: 'error',
  [TEST_RESULT_STATUS_NAMES.ERROR]: 'warning',
};

function verdictOf(metric: MetricResult): string {
  if (metric.not_applicable) return 'not applicable';
  if (metric.is_successful === true) return 'passed';
  if (metric.is_successful === false) return 'failed';
  return 'inconclusive';
}

/** Each metric's verdict, with the target it judged and its reason. */
export function MetricList({
  metrics,
}: {
  metrics: Record<string, MetricResult>;
}) {
  const entries = Object.entries(metrics);
  if (entries.length === 0) {
    return (
      <Typography variant="caption">{EXPLORER_COPY.NO_METRICS}</Typography>
    );
  }
  return (
    <Box component="ul" sx={{ m: 0, pl: 2 }}>
      {entries.map(([name, metric]) => (
        <Typography component="li" variant="caption" key={name}>
          <Box component="span" sx={{ fontWeight: 'fontWeightBold' }}>
            {name}
          </Box>
          {metric.target
            ? ` (${formatMetricTarget({ on: metric.target as MetricTargetOn }, undefined)})`
            : ''}
          {`: ${verdictOf(metric)}`}
          {metric.reason ? ` · ${metric.reason}` : ''}
        </Typography>
      ))}
    </Box>
  );
}

interface ExplorerResultChipProps {
  status: string | null;
  metrics: Record<string, MetricResult>;
  annotated?: boolean;
  pending?: boolean;
  /** Opens the result; without it the chip only shows the verdict. */
  onOpen?: () => void;
}

/** A result's verdict chip: metrics on hover, the result on click. */
export default function ExplorerResultChip({
  status,
  metrics,
  annotated = false,
  pending = false,
  onOpen,
}: ExplorerResultChipProps) {
  if (pending) {
    return (
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <CircularProgress size={16} aria-label={EXPLORER_COPY.RUNNING} />
      </Box>
    );
  }
  if (!status) {
    return (
      <Chip label={EXPLORER_COPY.NOT_RUN} size="small" variant="outlined" />
    );
  }
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
      <Tooltip title={<MetricList metrics={metrics} />} arrow placement="top">
        <Chip
          label={status}
          size="small"
          color={STATUS_COLOR[status] ?? 'default'}
          onClick={
            onOpen
              ? event => {
                  event.stopPropagation();
                  onOpen();
                }
              : undefined
          }
          aria-label={onOpen ? EXPLORER_COPY.RESULT_OF(status) : undefined}
        />
      </Tooltip>
      {annotated && (
        <Tooltip title={EXPLORER_COPY.ANNOTATED}>
          <RateReviewOutlinedIcon
            fontSize="small"
            color="action"
            aria-label={EXPLORER_COPY.ANNOTATED}
            role="img"
          />
        </Tooltip>
      )}
    </Box>
  );
}
