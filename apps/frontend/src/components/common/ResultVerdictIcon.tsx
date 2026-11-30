'use client';

import React from 'react';
import type { SvgIconProps } from '@mui/material/SvgIcon';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import CancelOutlinedIcon from '@mui/icons-material/CancelOutlined';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import RemoveCircleOutlineIcon from '@mui/icons-material/RemoveCircleOutline';
import {
  RESULT_VERDICT_LABEL,
  type ResultVerdict,
} from '@/constants/metric-results';

const ICON: Record<ResultVerdict, React.ElementType<SvgIconProps>> = {
  pass: CheckCircleOutlineIcon,
  fail: CancelOutlinedIcon,
  inconclusive: HelpOutlineIcon,
  not_applicable: RemoveCircleOutlineIcon,
};

// Not applicable and inconclusive are neither pass nor fail, so both stay neutral; the
// icon's shape and name tell them apart.
const COLOR: Record<ResultVerdict, string> = {
  pass: 'success.main',
  fail: 'error.main',
  inconclusive: 'text.secondary',
  not_applicable: 'text.secondary',
};

interface ResultVerdictIconProps {
  verdict: ResultVerdict;
  /** Read before the verdict, e.g. "Evaluation" gives "Evaluation: Failed". */
  context?: string;
  /** Icon size in theme spacing units. */
  size?: number;
}

/**
 * A stored result's verdict as an icon. Never colour alone: each verdict has its own shape,
 * and the icon is named for screen readers and on hover.
 */
export default function ResultVerdictIcon({
  verdict,
  context,
  size = 2,
}: ResultVerdictIconProps) {
  const Icon = ICON[verdict];
  const label = RESULT_VERDICT_LABEL[verdict];
  const name = context ? `${context}: ${label}` : label;
  // titleAccess names the icon (role img) and gives the native hover title.
  return (
    <Icon
      titleAccess={name}
      data-verdict={verdict}
      sx={{
        fontSize: theme => theme.spacing(size),
        color: COLOR[verdict],
        flexShrink: 0,
      }}
    />
  );
}
