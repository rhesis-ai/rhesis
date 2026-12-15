'use client';

import * as React from 'react';
import { Box, Button, Stack, Typography } from '@mui/material';
import type { FailureSample } from '@/utils/api-client/interfaces/dev-session';

/** The trace a row opens, and the step to open it at. */
export interface TraceRef {
  trace_id?: string;
  span_id?: string;
}

export const sampleText = (sample: FailureSample) =>
  `${sample.test ?? 'A conversation'}${sample.repeat > 0 ? ` (play ${sample.repeat + 1})` : ''}`;

/** One conversation in a list, with a button that opens its trace. */
export default function SampleRow({
  text,
  detail,
  action,
  trace,
  onOpenTrace,
}: {
  text: string;
  detail?: string | null;
  action: string;
  trace: TraceRef;
  onOpenTrace: (trace: TraceRef) => void;
}) {
  return (
    <Stack direction="row" spacing={1} alignItems="center">
      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Typography variant="body2">{text}</Typography>
        {detail && (
          <Typography variant="caption" color="text.secondary">
            {detail}
          </Typography>
        )}
      </Box>
      {trace.trace_id && (
        <Button size="small" onClick={() => onOpenTrace(trace)}>
          {action}
        </Button>
      )}
    </Stack>
  );
}
