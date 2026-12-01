'use client';

import React from 'react';
import {
  Box,
  Skeleton,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
} from '@mui/material';
import { CheckList } from '@/components/common/preflight/CheckList';
import { CheckState } from '@/components/common/preflight/types';

function placeholders(count: number, prefix: string): CheckState[] {
  return Array.from({ length: count }, (_, i) => ({
    check_id: `${prefix}-${i}`,
    label: '',
    status: 'running' as const,
    composite_key: `${prefix}-${i}`,
  }));
}

interface PreflightSkeletonProps {
  sharedRows: number;
  /** Above 1, the per-test-set checks render as a table, so the placeholder does too. */
  testSetCount: number;
  checksPerTestSet: number;
}

/**
 * Placeholder in the shape of the real result, built from the same components, so
 * nothing moves when the first checks land.
 */
export function PreflightSkeleton({
  sharedRows,
  testSetCount,
  checksPerTestSet,
}: PreflightSkeletonProps) {
  const noop = React.useCallback(() => {}, []);
  const empty = React.useMemo(() => new Set<string>(), []);

  if (testSetCount <= 1) {
    return (
      <CheckList
        checks={placeholders(sharedRows + checksPerTestSet, 'check')}
        expanded={empty}
        onToggle={noop}
        loading
      />
    );
  }

  return (
    <Box>
      <CheckList
        checks={placeholders(sharedRows, 'shared')}
        expanded={empty}
        onToggle={noop}
        loading
      />
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell>
              <Skeleton variant="text" width="60%" />
            </TableCell>
            <TableCell>
              <Skeleton variant="text" width="40%" />
            </TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          {Array.from({ length: testSetCount }, (_, i) => (
            <TableRow key={i}>
              <TableCell>
                <Skeleton variant="text" width="70%" />
              </TableCell>
              <TableCell>
                <Box sx={{ display: 'flex', gap: 1, alignItems: 'center' }}>
                  <Skeleton variant="circular" width={16} height={16} />
                  <Skeleton variant="text" width="60%" />
                </Box>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Box>
  );
}
