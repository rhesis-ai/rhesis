import React from 'react';
import { Box, Typography } from '@mui/material';
import { directoryCrumb, PAGE_HEADERS } from '@/constants/page-headers';

export const runName = ({ id, name }: { id: string; name?: string }) =>
  name?.trim() || `Run #${id.slice(0, 8)}`;

export const comparisonCrumbs = (run: { id: string; name?: string }) => [
  directoryCrumb(PAGE_HEADERS.testRuns),
  { label: runName(run), href: `/test-runs/${run.id}` },
  { label: 'Comparison', href: `/test-runs/${run.id}/compare` },
];

/** "<run> compared with", and the baseline beside it. */
export default function ComparisonTitle({
  name,
  children,
}: {
  name: string;
  children: React.ReactNode;
}) {
  return (
    <Box
      sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 2 }}
    >
      <Typography variant="h4" component="h1">
        {name}{' '}
        <Box
          component="span"
          sx={{ fontWeight: 'fontWeightRegular', color: 'text.secondary' }}
        >
          compared with
        </Box>
      </Typography>
      {children}
    </Box>
  );
}
