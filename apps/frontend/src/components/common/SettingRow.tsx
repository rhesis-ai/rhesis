import type React from 'react';
import { Box, Typography } from '@mui/material';

/** One setting in a settings card: its label, then its value. */
export default function SettingRow({
  label,
  children,
}: {
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Box sx={{ display: 'flex', gap: 2, py: 0.75 }}>
      <Typography
        variant="body2"
        color="text.secondary"
        sx={{ minWidth: theme => theme.spacing(20) }}
      >
        {label}
      </Typography>
      <Box>{children}</Box>
    </Box>
  );
}
