'use client';

import * as React from 'react';
import { alpha, Box, Theme, Typography } from '@mui/material';
import { getReviewBand } from '@/constants/outcomes';

/** Tinted by its band, so a card's nested rows read at a glance. */
function rowBackground(
  passRate: number | null,
  clickable: boolean
): (theme: Theme) => object {
  return theme => {
    const main =
      passRate === null
        ? theme.palette.grey[500]
        : theme.palette[getReviewBand(passRate).colorKey].main;
    const base = passRate === null ? 0.06 : 0.08;
    const hover = passRate === null ? 0.1 : 0.14;
    return {
      bgcolor: alpha(main, base),
      ...(clickable ? { '&:hover': { bgcolor: alpha(main, hover) } } : {}),
    };
  };
}

interface InsightsRateRowProps {
  name: string;
  /** Null when nothing reached a verdict, which shows as a dash. */
  passRate: number | null;
  /** Given only when the row drills down somewhere. */
  onOpen?: () => void;
}

/**
 * One name and its pass rate inside a card, shared by the requirement and span
 * views so both break their cards down the same way.
 */
export default function InsightsRateRow({
  name,
  passRate,
  onOpen,
}: InsightsRateRowProps) {
  const clickable = !!onOpen;
  return (
    <Box
      role={clickable ? 'button' : undefined}
      tabIndex={clickable ? 0 : undefined}
      onClick={onOpen}
      onKeyDown={
        clickable
          ? e => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                onOpen?.();
              }
            }
          : undefined
      }
      sx={[
        {
          display: 'flex',
          alignItems: 'center',
          gap: 1,
          py: 0.625,
          px: 1,
          cursor: clickable ? 'pointer' : 'default',
          borderRadius: 1,
        },
        rowBackground(passRate, clickable),
      ]}
    >
      <Typography
        variant="body2"
        sx={{
          flex: 1,
          minWidth: 0,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap',
        }}
        title={name}
      >
        {name}
      </Typography>
      <Typography
        variant="body2"
        fontWeight={600}
        sx={{
          flexShrink: 0,
          color:
            passRate === null
              ? 'text.secondary'
              : `${getReviewBand(passRate).colorKey}.main`,
        }}
      >
        {passRate === null ? '—' : `${passRate.toFixed(0)}%`}
      </Typography>
    </Box>
  );
}
