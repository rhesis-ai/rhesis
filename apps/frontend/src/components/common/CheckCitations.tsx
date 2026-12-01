'use client';

import React from 'react';
import { Box, Link, Typography } from '@mui/material';
import type { ResultCheck, UnitCheck } from '@/utils/result-checks';

interface CheckCitationsProps {
  check: ResultCheck;
  /** Opens the trace on a cited span; without it, the spans are plain text. */
  onOpenSpan?: (span: UnitCheck) => void;
  /** Which cited spans can be opened; by default those with a span and its trace. */
  canOpenSpan?: (span: UnitCheck) => boolean;
}

const hasSpanAndTrace = (span: UnitCheck) => !!(span.spanId && span.traceId);

/**
 * "Based on [4] lookup_order, [5] issue_refund": the spans a judge reading the trace cited,
 * each linking to the span. A span that can't be opened (a reported tool call, a trace that
 * isn't stored) stays plain text.
 */
export default function CheckCitations({
  check,
  onOpenSpan,
  canOpenSpan = hasSpanAndTrace,
}: CheckCitationsProps) {
  if (!check.cited?.length) return null;
  return (
    <Box
      sx={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'baseline',
        columnGap: 0.75,
        mt: 0.5,
      }}
      data-testid="check-citations"
    >
      <Typography variant="caption" color="text.secondary">
        Based on
      </Typography>
      {check.cited.map((span, position) => {
        const separator = position < (check.cited?.length ?? 0) - 1 ? ',' : '';
        return onOpenSpan && canOpenSpan(span) ? (
          <Link
            key={span.key}
            component="button"
            type="button"
            variant="caption"
            underline="hover"
            onClick={() => onOpenSpan(span)}
            aria-label={
              span.spanId
                ? `Open span ${span.name}`
                : `Open trace for ${span.name}`
            }
            sx={theme => ({ fontFamily: theme.typography.fontFamilyCode })}
          >
            {span.name}
            {separator}
          </Link>
        ) : (
          <Typography
            key={span.key}
            variant="caption"
            sx={theme => ({ fontFamily: theme.typography.fontFamilyCode })}
          >
            {span.name}
            {separator}
          </Typography>
        );
      })}
    </Box>
  );
}
