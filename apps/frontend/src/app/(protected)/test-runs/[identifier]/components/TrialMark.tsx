import React from 'react';
import { alpha, Box } from '@mui/material';
import CheckIcon from '@mui/icons-material/Check';
import CloseIcon from '@mui/icons-material/Close';
import PriorityHighIcon from '@mui/icons-material/PriorityHigh';
import RemoveIcon from '@mui/icons-material/Remove';
import type { TestResultStatus } from '@/constants/outcomes';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  getEffectiveTestResultStatus,
  getTestResultLabel,
} from '@/utils/test-result-status';
import { BORDER_RADIUS } from '@/styles/theme-constants';

const MARK: Record<
  TestResultStatus,
  { Icon: typeof CheckIcon; tone?: 'success' | 'error' | 'warning' }
> = {
  Pass: { Icon: CheckIcon, tone: 'success' },
  Fail: { Icon: CloseIcon, tone: 'error' },
  Error: { Icon: PriorityHighIcon, tone: 'warning' },
  Inconclusive: { Icon: RemoveIcon },
};

/** How one trial went, as a small coloured mark. */
export default function TrialMark({
  result,
  size = 'small',
}: {
  result: TestResultDetail;
  size?: 'small' | 'medium';
}) {
  const { Icon, tone } = MARK[getEffectiveTestResultStatus(result)];
  return (
    <Box
      component="span"
      sx={theme => ({
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        flexShrink: 0,
        width: theme.spacing(size === 'small' ? 2 : 3),
        height: theme.spacing(size === 'small' ? 2 : 3),
        borderRadius: BORDER_RADIUS.xs,
        bgcolor: tone
          ? alpha(theme.palette[tone].main, 0.12)
          : theme.palette.action.selected,
        color: tone ? theme.palette[tone].dark : theme.palette.text.secondary,
      })}
    >
      <Icon
        titleAccess={getTestResultLabel(result)}
        sx={theme => ({
          fontSize: theme.spacing(size === 'small' ? 1.5 : 2.25),
        })}
      />
    </Box>
  );
}
