'use client';

import React from 'react';
import { Box, Chip, Tooltip, Typography } from '@mui/material';
import type { TestNode } from '@/utils/api-client/interfaces/explorer';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { hasSimulation, userMessages } from '@/utils/test-spec';
import { EXPLORER_COPY, askText, fullSpec, hasHistory } from './explorer-tests';

// Labels keep their size; only the test's text gives way.
const KEEP = { flexShrink: 0 } as const;

const ELLIPSIS = {
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
} as const;

/** Whether a test has a simulation, its message count and history, then what it asks. */
export function TestCell({
  test,
  tooltip,
}: {
  test: Pick<TestNode, 'spec'>;
  /** Shown on hover in place of the ask. */
  tooltip?: React.ReactNode;
}) {
  const spec = fullSpec(test);
  const sent = userMessages(spec).length;
  const text = askText(test) || '-';
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
      {hasSimulation(spec) && (
        <Chip
          label={SPEC_COPY.SIMULATION}
          size="small"
          variant="outlined"
          sx={KEEP}
        />
      )}
      {sent > 0 && (
        <Typography
          variant="caption"
          color="text.secondary"
          sx={{ ...KEEP, whiteSpace: 'nowrap' }}
        >
          {SPEC_COPY.MESSAGE_COUNT(sent)}
        </Typography>
      )}
      {hasHistory(test) && (
        <Chip
          label={EXPLORER_COPY.HISTORY}
          size="small"
          variant="outlined"
          sx={KEEP}
        />
      )}
      <Tooltip title={tooltip ?? text} arrow placement="top">
        <Typography variant="body2" sx={ELLIPSIS}>
          {text}
        </Typography>
      </Tooltip>
    </Box>
  );
}

/** The reply a test got, its error in error colour, or that it is still running. */
export function ReplyCell({
  text,
  error,
  pending,
}: {
  text: string;
  error: boolean;
  pending: boolean;
}) {
  if (pending) {
    return (
      <Typography variant="body2" color="text.secondary">
        {EXPLORER_COPY.RUNNING}
      </Typography>
    );
  }
  return (
    <Tooltip title={text} arrow placement="top">
      <Typography
        variant="body2"
        color={error ? 'error' : undefined}
        sx={ELLIPSIS}
      >
        {text || '-'}
      </Typography>
    </Tooltip>
  );
}
