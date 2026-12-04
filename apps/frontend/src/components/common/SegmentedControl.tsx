'use client';

import * as React from 'react';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import useMediaQuery from '@mui/material/useMediaQuery';
import { alpha, useTheme } from '@mui/material/styles';
import { BORDER_RADIUS, rem } from '@/styles/theme-constants';

export interface Segment<T extends string> {
  value: T;
  label: string;
  icon?: React.ReactElement;
}

interface SegmentedControlProps<T extends string> {
  /** Id of the visible label naming the control. */
  labelledBy: string;
  segments: Segment<T>[];
  value: T;
  onChange: (value: T) => void;
  'data-testid'?: string;
}

/**
 * One choice of a few, as joined buttons in the look of PrimarySegmentedPills.
 * Exclusive and required: pressing the chosen segment keeps it. It stays a
 * ToggleButtonGroup, so each segment is a pressed or unpressed button. Its
 * height is the control height, so it lines up with fields next to it. Joined
 * buttons can't wrap, so below `sm` the segments stack at full width.
 */
export default function SegmentedControl<T extends string>({
  labelledBy,
  segments,
  value,
  onChange,
  'data-testid': testId,
}: SegmentedControlProps<T>) {
  const theme = useTheme();
  const narrow = useMediaQuery(theme.breakpoints.down('sm'), { noSsr: true });
  return (
    <ToggleButtonGroup
      exclusive
      size="small"
      color="primary"
      value={value}
      orientation={narrow ? 'vertical' : 'horizontal'}
      fullWidth={narrow}
      aria-labelledby={labelledBy}
      data-testid={testId}
      onChange={(_e, next: T | null) => {
        if (next !== null) onChange(next);
      }}
      sx={{
        // Never wider than its container: the segments wrap instead.
        flexWrap: narrow ? undefined : 'wrap',
        border: 1,
        borderColor: 'primary.main',
        // A pill can't hold stacked segments; a rounded box can.
        borderRadius: narrow ? BORDER_RADIUS.md : BORDER_RADIUS.pill,
        overflow: 'hidden',
        '& .MuiToggleButton-root': {
          px: 2,
          py: 1,
          gap: 0.5,
          m: 0,
          border: 0,
          borderRadius: 0,
          textTransform: 'none',
          fontSize: rem(14),
          fontWeight: 700,
          lineHeight: rem(22),
          color: 'primary.main',
          justifyContent: narrow ? 'flex-start' : 'center',
          whiteSpace: 'nowrap',
          transition: 'background-color 0.15s, color 0.15s',
          '&:hover': { bgcolor: t => alpha(t.palette.primary.main, 0.06) },
          '&.Mui-focusVisible': {
            outline: '2px solid',
            outlineColor: 'primary.main',
            outlineOffset: -2,
            zIndex: 1,
          },
        },
        '& .MuiToggleButton-root + .MuiToggleButton-root': {
          [narrow ? 'borderTop' : 'borderLeft']: 1,
          borderColor: 'primary.main',
        },
        '& .MuiToggleButton-root.Mui-selected': {
          bgcolor: 'primary.main',
          color: 'primary.contrastText',
          '&:hover': { bgcolor: 'primary.dark' },
        },
        '& .MuiSvgIcon-root': { fontSize: rem(20) },
      }}
    >
      {segments.map(segment => (
        <ToggleButton key={segment.value} value={segment.value}>
          {segment.icon}
          {segment.label}
        </ToggleButton>
      ))}
    </ToggleButtonGroup>
  );
}
