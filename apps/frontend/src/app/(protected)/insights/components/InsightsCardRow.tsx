'use client';

import React from 'react';
import { Box, IconButton } from '@mui/material';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import { INSIGHTS_GRID_COLUMNS } from './insights-grid';

interface InsightsCardRowProps {
  /** Whether any card in the row has details to show. */
  canExpand: boolean;
  expanded: boolean;
  onToggle: () => void;
  /** Names the row as a list, when its cards are list items. */
  listLabel?: string;
  children: React.ReactNode;
}

/** One row of insights cards, with the arrow that opens and closes their details. */
export default function InsightsCardRow({
  canExpand,
  expanded,
  onToggle,
  listLabel,
  children,
}: InsightsCardRowProps) {
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      {canExpand && (
        <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}>
          <IconButton
            size="small"
            aria-label={expanded ? 'Collapse row' : 'Expand row'}
            aria-expanded={expanded}
            onClick={onToggle}
            sx={{ color: 'text.secondary' }}
          >
            <ExpandMoreIcon
              sx={{
                transition: 'transform 0.2s ease',
                transform: expanded ? 'rotate(180deg)' : 'rotate(0deg)',
              }}
            />
          </IconButton>
        </Box>
      )}

      <Box
        component={listLabel ? 'ul' : 'div'}
        aria-label={listLabel}
        sx={{
          listStyle: 'none',
          m: 0,
          p: 0,
          display: 'grid',
          gridTemplateColumns: INSIGHTS_GRID_COLUMNS,
          gap: 1.25,
          alignItems: 'stretch',
        }}
      >
        {children}
      </Box>
    </Box>
  );
}
