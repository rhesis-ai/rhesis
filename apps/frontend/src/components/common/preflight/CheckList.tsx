'use client';

import React from 'react';
import {
  Box,
  Collapse,
  List,
  Skeleton,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Typography,
} from '@mui/material';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { CheckStatusIcon } from '@/components/common/preflight/CheckStatusIcon';
import {
  CheckState,
  checkDescription,
} from '@/components/common/preflight/types';

interface CheckListProps {
  checks: CheckState[];
  expanded: Set<string>;
  onToggle: (key: string) => void;
  /** Placeholder rows: same markup, so the real rows land at the same height. */
  loading?: boolean;
}

/** The flat list of checks: every check when one test set runs, the shared ones otherwise. */
export function CheckList({
  checks,
  expanded,
  onToggle,
  loading = false,
}: CheckListProps) {
  return (
    <List dense disablePadding>
      {checks.map(check => {
        // A warning's detail is what to fix, so it stays open; other details fold.
        const warning = check.status === 'warning';
        const expandable = !loading && !!check.detail && !warning;
        const isExpanded = warning || expanded.has(check.composite_key);
        const text = (
          <ListItemText
            primary={loading ? <Skeleton width="40%" /> : check.label}
            secondary={
              loading ? <Skeleton width="60%" /> : checkDescription(check)
            }
            primaryTypographyProps={{ variant: 'body2' }}
            secondaryTypographyProps={{ variant: 'caption' }}
          />
        );
        const icon = (
          <ListItemIcon sx={{ minWidth: theme => theme.spacing(4.5) }}>
            {loading ? (
              <Skeleton variant="circular" width={20} height={20} />
            ) : (
              <CheckStatusIcon status={check.status} />
            )}
          </ListItemIcon>
        );

        return (
          // One list item per check, holding its row and its detail.
          <Box component="li" key={check.composite_key}>
            {expandable ? (
              <ListItemButton
                onClick={() => onToggle(check.composite_key)}
                aria-expanded={isExpanded}
                sx={{ py: 0.5, borderRadius: 1 }}
              >
                {icon}
                {text}
                {isExpanded ? (
                  <ExpandLessIcon fontSize="small" color="action" />
                ) : (
                  <ExpandMoreIcon fontSize="small" color="action" />
                )}
              </ListItemButton>
            ) : (
              <ListItem component="div" sx={{ py: 0.5 }}>
                {icon}
                {text}
              </ListItem>
            )}
            {!loading && check.detail && (expandable || warning) && (
              <Collapse in={isExpanded}>
                <Box
                  sx={{
                    ml: 6.5,
                    mr: 2,
                    mb: 1,
                    p: 1.5,
                    bgcolor: 'action.hover',
                    borderRadius: 1, // Intentional: MUI sx multiplier of theme.shape.borderRadius
                  }}
                >
                  <Typography
                    variant="caption"
                    color="text.secondary"
                    sx={{ whiteSpace: 'pre-line' }}
                  >
                    {check.detail}
                  </Typography>
                </Box>
              </Collapse>
            )}
          </Box>
        );
      })}
    </List>
  );
}
