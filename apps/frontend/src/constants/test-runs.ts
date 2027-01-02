import type { ComponentType } from 'react';
import BlockIcon from '@mui/icons-material/Block';
import CancelOutlinedIcon from '@mui/icons-material/CancelOutlined';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import HourglassEmptyIcon from '@mui/icons-material/HourglassEmpty';
import PlayCircleOutlineIcon from '@mui/icons-material/PlayCircleOutline';
import WarningAmberOutlinedIcon from '@mui/icons-material/WarningAmberOutlined';

export type RunStatus =
  | 'queued'
  | 'progress'
  | 'completed'
  | 'partial'
  | 'failed'
  | 'cancelled';

export const RUN_STATUS_COLOR: Record<
  RunStatus,
  'default' | 'info' | 'warning' | 'success' | 'error'
> = {
  queued: 'default',
  progress: 'info',
  completed: 'success',
  partial: 'warning',
  failed: 'error',
  cancelled: 'default',
};

export const RUN_STATUS_LABEL: Record<RunStatus, string> = {
  queued: 'Queued',
  progress: 'In Progress',
  completed: 'Completed',
  partial: 'Partial',
  failed: 'Failed',
  cancelled: 'Cancelled',
};

export const RUN_STATUS_ICON: Record<RunStatus, ComponentType> = {
  queued: HourglassEmptyIcon,
  progress: PlayCircleOutlineIcon,
  completed: CheckCircleOutlineIcon,
  partial: WarningAmberOutlinedIcon,
  failed: CancelOutlinedIcon,
  cancelled: BlockIcon,
};

export function isTerminalRunStatus(status: string): boolean {
  return ['completed', 'partial', 'failed', 'cancelled'].includes(status);
}

export const EXECUTION_MODE = {
  PARALLEL: 'Parallel',
  SEQUENTIAL: 'Sequential',
} as const;
export type ExecutionMode =
  (typeof EXECUTION_MODE)[keyof typeof EXECUTION_MODE];

/** Most trials per test in one run; the backend's MAX_RUN_TRIALS. */
export const MAX_RUN_TRIALS = 10;

/** "1 trial" or "3 trials". A run without the setting plays each test once. */
export function trialsLabel(trials: number | null | undefined): string {
  return trials && trials > 1 ? `${trials} trials` : '1 trial';
}

/** What the worker runs when a run names no mode of its own. */
export const DEFAULT_EXECUTION_MODE = EXECUTION_MODE.PARALLEL;

/** The mode a run executed in, for a settings row.
 *
 * Runs started before the mode was always recorded have none, and they still
 * ran in one. Naming the default beats printing "Default", which is not a mode
 * and leaves the reader to guess which one it stands for.
 */
export function executionModeLabel(mode: string | null | undefined): string {
  return mode ? mode : `Default · ${DEFAULT_EXECUTION_MODE}`;
}
