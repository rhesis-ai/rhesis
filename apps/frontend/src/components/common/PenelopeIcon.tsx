'use client';

import * as React from 'react';
import { Box, type SxProps, type Theme } from '@mui/material';

/** Penelope, the Rhesis testing agent who plays the user in a simulation. */
export const PENELOPE_EMOJI = String.fromCodePoint(
  0x1f9b8,
  0x200d,
  0x2640,
  0xfe0f
);

interface PenelopeIconProps {
  /** Spacing units, so the emoji scales with the theme. */
  size?: number;
  /** Leave out of the accessibility tree when text beside it already names Penelope. */
  decorative?: boolean;
  sx?: SxProps<Theme>;
}

export default function PenelopeIcon({
  size = 2.5,
  decorative = false,
  sx,
}: PenelopeIconProps) {
  return (
    <Box
      component="span"
      {...(decorative
        ? { 'aria-hidden': true }
        : { role: 'img', 'aria-label': 'Penelope' })}
      sx={[
        {
          fontSize: theme => theme.spacing(size),
          lineHeight: 1,
          userSelect: 'none',
        },
        ...(Array.isArray(sx) ? sx : [sx]),
      ]}
    >
      {PENELOPE_EMOJI}
    </Box>
  );
}
