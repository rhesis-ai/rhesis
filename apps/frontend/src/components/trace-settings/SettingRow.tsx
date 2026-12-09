'use client';

import * as React from 'react';
import { Box, Typography } from '@mui/material';

/** One setting: its label and explanation on the left, its control on the right. */
export default function SettingRow({
  labelId,
  label,
  description,
  children,
  divider = true,
}: {
  labelId: string;
  label: string;
  description: React.ReactNode;
  children: React.ReactNode;
  divider?: boolean;
}) {
  return (
    <Box
      sx={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        columnGap: 4,
        rowGap: 1.5,
        py: 2,
        borderBottom: divider ? 1 : 0,
        borderColor: 'divider',
      }}
    >
      <Box sx={{ flex: '1 1 320px', minWidth: 0 }}>
        <Typography id={labelId} variant="subtitle1" component="h3">
          {label}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          {description}
        </Typography>
      </Box>
      <Box sx={{ flex: '0 1 280px', minWidth: 0 }}>{children}</Box>
    </Box>
  );
}
