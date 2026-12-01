'use client';

import React from 'react';
import {
  Box,
  Collapse,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import KeyboardArrowDownIcon from '@mui/icons-material/KeyboardArrowDown';
import KeyboardArrowUpIcon from '@mui/icons-material/KeyboardArrowUp';
import { CheckStatusIcon } from '@/components/common/preflight/CheckStatusIcon';
import { CheckList } from '@/components/common/preflight/CheckList';
import {
  CheckState,
  TestSetGroup,
  groupStatus,
} from '@/components/common/preflight/types';

interface TestSetTableProps {
  groups: TestSetGroup[];
  expanded: Set<string>;
  onToggle: (key: string) => void;
}

function GroupDetails({
  checks,
  expanded,
  onToggle,
}: {
  checks: CheckState[];
  expanded: Set<string>;
  onToggle: (key: string) => void;
}) {
  return (
    <Box sx={{ py: 1 }}>
      <CheckList checks={checks} expanded={expanded} onToggle={onToggle} />
    </Box>
  );
}

/**
 * One row per test set: what it is called, how its checks came out, and the checks
 * themselves a click away. Replaces a heading and four rows per set, which ran off
 * the bottom of the drawer as soon as a tag matched more than two sets.
 */
export function TestSetTable({
  groups,
  expanded,
  onToggle,
}: TestSetTableProps) {
  return (
    <Table size="small" stickyHeader>
      <TableHead>
        <TableRow>
          <TableCell>Test set</TableCell>
          <TableCell>Checks</TableCell>
          <TableCell padding="checkbox" />
        </TableRow>
      </TableHead>
      <TableBody>
        {groups.map(group => {
          const isExpanded = expanded.has(group.id);
          const status = groupStatus(group.checks);
          return (
            <React.Fragment key={group.id}>
              <TableRow
                hover
                onClick={() => onToggle(group.id)}
                sx={{ cursor: 'pointer' }}
              >
                <TableCell component="th" scope="row">
                  <Tooltip title={group.name}>
                    <Typography variant="body2" noWrap>
                      {group.name}
                    </Typography>
                  </Tooltip>
                </TableCell>
                <TableCell>
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                    <CheckStatusIcon status={status.status} compact />
                    <Typography variant="body2" color="text.secondary" noWrap>
                      {status.text}
                    </Typography>
                  </Box>
                </TableCell>
                <TableCell padding="checkbox">
                  {/* The row itself toggles; this is the keyboard and screen-reader way in. */}
                  <Box
                    component="button"
                    type="button"
                    aria-label={`${isExpanded ? 'Hide' : 'Show'} checks for ${group.name}`}
                    aria-expanded={isExpanded}
                    onClick={event => {
                      event.stopPropagation();
                      onToggle(group.id);
                    }}
                    sx={{
                      display: 'inline-flex',
                      p: 0.5,
                      border: 0,
                      bgcolor: 'transparent',
                      color: 'text.secondary',
                      cursor: 'pointer',
                    }}
                  >
                    {isExpanded ? (
                      <KeyboardArrowUpIcon fontSize="small" />
                    ) : (
                      <KeyboardArrowDownIcon fontSize="small" />
                    )}
                  </Box>
                </TableCell>
              </TableRow>
              {/* The theme floors every row at 48px; the detail row must shrink to nothing. */}
              <TableRow sx={{ height: 'auto' }}>
                <TableCell
                  colSpan={3}
                  sx={{
                    py: 0,
                    height: 'auto',
                    borderBottom: isExpanded ? undefined : 'none',
                  }}
                >
                  <Collapse in={isExpanded} unmountOnExit>
                    <GroupDetails
                      checks={group.checks}
                      expanded={expanded}
                      onToggle={onToggle}
                    />
                  </Collapse>
                </TableCell>
              </TableRow>
            </React.Fragment>
          );
        })}
      </TableBody>
    </Table>
  );
}
