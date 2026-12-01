'use client';

import React from 'react';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import RadioButtonUncheckedIcon from '@mui/icons-material/RadioButtonUnchecked';
import SkipNextIcon from '@mui/icons-material/SkipNext';
import WarningAmberIcon from '@mui/icons-material/WarningAmber';
import { CheckStatus } from '@/components/common/preflight/types';

interface CheckStatusIconProps {
  status: CheckStatus;
  /** Accessible name — without it the icon is decorative and the row text carries the meaning. */
  label?: string;
  /** Smaller icon for table cells. */
  compact?: boolean;
}

/**
 * A check that has not reported yet gets a quiet empty circle, not a spinner:
 * one run puts up to twenty of these on screen at once, and twenty spinners read
 * as something being wrong. The panel's progress bar is the one moving part.
 */
export function CheckStatusIcon({
  status,
  label,
  compact = false,
}: CheckStatusIconProps) {
  const props = {
    fontSize: compact ? ('small' as const) : ('medium' as const),
    titleAccess: label,
  };

  switch (status) {
    case 'running':
      return <RadioButtonUncheckedIcon color="disabled" {...props} />;
    case 'passed':
      return <CheckCircleOutlineIcon color="success" {...props} />;
    case 'failed':
      return <ErrorOutlineIcon color="error" {...props} />;
    case 'warning':
      return <WarningAmberIcon color="warning" {...props} />;
    case 'skipped':
      return <SkipNextIcon color="disabled" {...props} />;
  }
}
