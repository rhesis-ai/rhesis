'use client';

import * as React from 'react';
import ToggleButton from '@mui/material/ToggleButton';
import ToggleButtonGroup from '@mui/material/ToggleButtonGroup';
import useMediaQuery from '@mui/material/useMediaQuery';
import { useTheme } from '@mui/material/styles';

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
 * One choice of a few, as joined buttons. Exclusive and required: pressing the
 * chosen segment keeps it. Its height and selected colour come from the theme's
 * small ToggleButton, so it lines up with small fields next to it. Joined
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
        '& .MuiToggleButton-root': {
          px: 1.75,
          gap: 1,
          textTransform: 'none',
          typography: 'body2',
          fontWeight: 'medium',
          justifyContent: narrow ? 'flex-start' : 'center',
          whiteSpace: 'nowrap',
        },
        '& .MuiToggleButton-root:not(.Mui-selected)': { color: 'text.primary' },
        // An outline as well as the colours, so the chosen one never shows by colour alone.
        '& .MuiToggleButton-root.Mui-selected': {
          bgcolor: 'action.selected',
          borderColor: 'primary.main',
          zIndex: 1,
        },
        '& .MuiSvgIcon-root': {
          fontSize: t => t.typography.h6.fontSize,
        },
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
