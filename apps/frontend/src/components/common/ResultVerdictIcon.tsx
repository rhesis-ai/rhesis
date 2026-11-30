'use client';

import React from 'react';
import { Typography } from '@mui/material';
import type { SvgIconProps } from '@mui/material/SvgIcon';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import CancelOutlinedIcon from '@mui/icons-material/CancelOutlined';
import HelpOutlineIcon from '@mui/icons-material/HelpOutline';
import RemoveCircleOutlineIcon from '@mui/icons-material/RemoveCircleOutline';
import {
  RESULT_VERDICT,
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

/** What a neutral verdict means, shown as text so it needs no hover. */
const NEUTRAL_MEANING: Partial<Record<ResultVerdict, string>> = {
  not_applicable: 'Not applicable: nothing to judge',
  inconclusive: 'Inconclusive: no verdict reached',
};

/** A verdict the API sent that this client doesn't know reads as no verdict. */
export function knownVerdict(
  verdict: string | undefined | null
): ResultVerdict {
  return verdict && verdict in ICON
    ? (verdict as ResultVerdict)
    : RESULT_VERDICT.INCONCLUSIVE;
}

interface ResultVerdictIconProps {
  verdict: ResultVerdict | string;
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
  const known = knownVerdict(verdict);
  const Icon = ICON[known];
  const label = RESULT_VERDICT_LABEL[known];
  const name = context ? `${context}: ${label}` : label;
  // titleAccess names the icon (role img) and gives the native hover title.
  return (
    <Icon
      titleAccess={name}
      data-verdict={known}
      sx={{
        fontSize: theme => theme.spacing(size),
        color: COLOR[known],
        flexShrink: 0,
      }}
    />
  );
}

/**
 * For a not applicable or inconclusive result, the verdict's meaning as visible text, so
 * the two neutral icons are told apart without hovering. Nothing for a pass or a fail.
 */
export function NeutralVerdictText({
  verdict,
}: {
  verdict: ResultVerdict | string;
}) {
  const meaning = NEUTRAL_MEANING[knownVerdict(verdict)];
  if (!meaning) return null;
  return (
    <Typography variant="caption" color="text.secondary">
      {meaning}
    </Typography>
  );
}
