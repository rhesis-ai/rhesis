'use client';

import { Typography, type TypographyProps } from '@mui/material';
import { formatDelta } from '@/utils/test-run-batch-compare';

/** A pass-rate change. Green up, red down, and the sign is always in the text. */
export default function RateDelta({
  delta,
  variant = 'body2',
}: {
  delta: number;
  variant?: TypographyProps['variant'];
}) {
  const text = formatDelta(delta);
  const color =
    text === formatDelta(0)
      ? 'text.secondary'
      : delta > 0
        ? 'success.dark'
        : 'error.dark';
  return (
    <Typography
      component="span"
      variant={variant}
      sx={{ color, fontVariantNumeric: 'tabular-nums' }}
    >
      {text}
    </Typography>
  );
}
