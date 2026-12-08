'use client';

import React from 'react';
import { Box, Tooltip } from '@mui/material';
import HistoryIcon from '@mui/icons-material/History';
import type { OverrideMarker } from '@/utils/api-client/interfaces/test-results';
import { ANNOTATION_COPY } from './annotation-copy';

export interface CarriedReviewIndicatorProps {
  override: OverrideMarker;
  /** The verdict that stands: the reviewer's. */
  verdict: boolean | null;
}

/**
 * A reviewer's verdict a re-score carried over from an earlier run, in the warning colour
 * when this run's judge reached the other verdict.
 */
export default function CarriedReviewIndicator({
  override,
  verdict,
}: CarriedReviewIndicatorProps) {
  // An inconclusive judge reached no verdict to disagree with.
  const disagrees =
    override.original_value != null &&
    verdict != null &&
    override.original_value !== verdict;
  const label = disagrees
    ? ANNOTATION_COPY.carriedDisagrees
    : ANNOTATION_COPY.carried;
  return (
    <Tooltip title={label}>
      <Box
        role="img"
        aria-label={label}
        sx={{ display: 'flex', alignItems: 'center' }}
      >
        <HistoryIcon
          fontSize="small"
          sx={{ color: disagrees ? 'warning.main' : 'text.secondary' }}
        />
      </Box>
    </Tooltip>
  );
}
