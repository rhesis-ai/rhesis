'use client';

import * as React from 'react';
import { Typography } from '@mui/material';

/**
 * The heading over a card's nested breakdown, shared so the requirement and span
 * views label theirs the same way.
 */
export default function InsightsSectionLabel({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <Typography
      variant="caption"
      fontWeight={600}
      color="text.secondary"
      sx={{
        display: 'block',
        mb: 1,
        textTransform: 'uppercase',
        letterSpacing: '0.03em',
      }}
    >
      {children}
    </Typography>
  );
}
