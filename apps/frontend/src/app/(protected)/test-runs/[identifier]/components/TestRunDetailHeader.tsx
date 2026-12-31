'use client';

import React from 'react';
import Link from 'next/link';
import { Box, Chip, Typography, IconButton, Tooltip } from '@mui/material';
import EditIcon from '@mui/icons-material/Edit';
import CompareArrowsOutlinedIcon from '@mui/icons-material/CompareArrowsOutlined';
import RestartAltOutlinedIcon from '@mui/icons-material/RestartAltOutlined';
import RefreshIcon from '@mui/icons-material/Refresh';
import { useQueryClient } from '@tanstack/react-query';
import { useAccessibilityMode } from '@/hooks/useAccessibilityMode';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { testRunKeys, testRunUsageKeys } from '@/constants/query-keys';
import { Fab, FabGroup } from '@/components/common/Fab';
import { BiotechIcon, DownloadIcon } from '@/components/icons';
import { formatDate } from '@/utils/date';
import { getTestRunDisplayTimestamp } from '@/utils/test-run-utils';
import { experimentHref } from '@/utils/experiment-links';
import { shortVersion } from '@/utils/api-client/interfaces/parameters';
import { TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import { developmentOf } from '../../components/RunNameCell';
import TestRunSummarizeFab from './TestRunSummarizeFab';
import {
  isTerminalRunStatus,
  type RunStatus,
  RUN_STATUS_COLOR,
  RUN_STATUS_LABEL,
  RUN_STATUS_ICON,
} from '@/constants/test-runs';
import { rem } from '@/styles/theme-constants';

/**
 * The three pieces of this page's header, shaped to fill `PageLayout`'s
 * `title` / `metadata` / `actions` slots.
 *
 * They are not one component any more. Rendering a self-contained header
 * inside the page body meant `PageLayout` drew its own header block for the
 * breadcrumbs -- margin and all -- and this one drew a second below it, so
 * the page paid for two headers where every other screen pays for one.
 * Requirements is the reference: hand the parts to `PageLayout` and let it
 * own the spacing.
 */

export function TestRunTitle({
  testRun,
  onRename,
  canRename = true,
}: {
  testRun: TestRunDetail;
  onRename: () => void;
  /** Gate the rename button on server-driven affordances (default true). */
  canRename?: boolean;
}) {
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minWidth: 0 }}>
      <Typography
        variant="h4"
        component="h1"
        noWrap
        sx={{
          fontWeight: 700,
          color: theme => theme.palette.greyscale.title,
        }}
      >
        {testRun.name?.trim() || 'Test Run'}
      </Typography>
      {canRename && (
        <Tooltip title="Rename test run">
          <IconButton size="small" onClick={onRename} aria-label="Rename">
            <EditIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      )}
    </Box>
  );
}

export function TestRunMetadata({ testRun }: { testRun: TestRunDetail }) {
  const creatorName =
    testRun.user?.name || testRun.user?.email || 'Unknown user';
  const createdOn = formatDate(getTestRunDisplayTimestamp(testRun));
  const development = developmentOf(testRun);

  return (
    <Box>
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 1.5,
          flexWrap: 'wrap',
        }}
      >
        <Typography
          variant="body2"
          sx={{ color: theme => theme.palette.greyscale.subtitle }}
        >
          created by: {creatorName}
          <Box component="span" sx={{ mx: 2 }}>
            |
          </Box>
          created on: {createdOn}
        </Typography>
        <RunStatusPill testRun={testRun} />
      </Box>
      <ExperimentLink testRun={testRun} />
      {development && (
        <Typography variant="body2" color="text.secondary">
          {development}
        </Typography>
      )}
    </Box>
  );
}

export function TestRunActions({
  testRun,
  onCompare,
  onDownload,
  onRerun,
  isDownloading = false,
  canRerun = true,
  rerunTooltip = 'Re-run test',
  canCompare = true,
}: {
  testRun: TestRunDetail;
  onCompare: () => void;
  onDownload: () => void;
  onRerun: () => void;
  isDownloading?: boolean;
  canRerun?: boolean;
  /** Tooltip for the re-run FAB (e.g. when disabled because the test set was deleted). */
  rerunTooltip?: string;
  canCompare?: boolean;
}) {
  return (
    <FabGroup>
      <RefreshRunFab testRun={testRun} />
      <TestRunSummarizeFab testRun={testRun} />
      <Fab
        icon={<CompareArrowsOutlinedIcon />}
        tooltip={
          canCompare
            ? 'Compare runs'
            : 'No other test runs on this test set to compare against'
        }
        onClick={onCompare}
        disabled={!canCompare}
        aria-label="Compare runs"
      />
      <Fab
        icon={<DownloadIcon />}
        tooltip="Download results"
        onClick={onDownload}
        loading={isDownloading}
        aria-label="Download results"
      />
      <Fab
        icon={<RestartAltOutlinedIcon />}
        tooltip={rerunTooltip}
        onClick={onRerun}
        disabled={!canRerun}
        aria-label="Re-run test"
      />
    </FabGroup>
  );
}

/**
 * Accessibility mode keeps a running test run still -- nothing updates on its
 * own (WCAG 2.2.2) -- so this reloads its status, results and usage on demand.
 */
function RefreshRunFab({ testRun }: { testRun: TestRunDetail }) {
  const accessibilityMode = useAccessibilityMode();
  const queryClient = useQueryClient();
  const announce = useAnnounce();
  const [refreshing, setRefreshing] = React.useState(false);
  const [refreshCount, setRefreshCount] = React.useState(0);
  const status = testRun.status?.name?.toLowerCase() ?? '';
  // Stays after the run finishes, so focus isn't dropped from under the user.
  const [wasRunning] = React.useState(() => !isTerminalRunStatus(status));

  // Runs after the refetched run has rendered, so it reads the new state.
  React.useEffect(() => {
    if (refreshCount > 0) announce(describeRefreshedRun(testRun));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per refresh
  }, [refreshCount]);

  if (!accessibilityMode || !wasRunning) return null;

  const refresh = async () => {
    setRefreshing(true);
    try {
      // Prefixes: the run's detail and verdict matrix, and its usage figures.
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: testRunKeys.all() }),
        queryClient.invalidateQueries({ queryKey: testRunUsageKeys.all() }),
      ]);
      setRefreshCount(n => n + 1);
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <Fab
      icon={<RefreshIcon />}
      tooltip="Refresh results"
      onClick={refresh}
      loading={refreshing}
      aria-label="Refresh results"
    />
  );
}

export function describeRefreshedRun(testRun: TestRunDetail): string {
  const name = testRun.status?.name?.toLowerCase() as RunStatus | undefined;
  const label = (name && RUN_STATUS_LABEL[name]) || testRun.status?.name;
  const parts = ['Results updated.'];
  if (label) parts.push(`Status: ${label}.`);
  if (testRun.stats?.total) {
    parts.push(
      `${testRun.stats.passed} of ${testRun.stats.total} tests passed.`
    );
  }
  return parts.join(' ');
}

function RunStatusPill({ testRun }: { testRun: TestRunDetail }) {
  const backendStatus = (testRun.status?.name?.toLowerCase() ??
    'completed') as RunStatus;
  const status: RunStatus = RUN_STATUS_LABEL[backendStatus]
    ? backendStatus
    : 'completed';
  const Icon = RUN_STATUS_ICON[status];

  return (
    // role="status": a live run's change to Completed/Failed is announced
    // without moving focus.
    <Chip
      role="status"
      icon={<Icon />}
      label={RUN_STATUS_LABEL[status]}
      color={RUN_STATUS_COLOR[status]}
      size="small"
      sx={{ fontWeight: 600 }}
    />
  );
}

function ExperimentLink({ testRun }: { testRun: TestRunDetail }) {
  if (!testRun.experiment_id) return null;

  const version =
    typeof testRun.attributes?.parameter_version === 'string'
      ? testRun.attributes.parameter_version
      : undefined;
  const experimentName =
    (testRun.attributes?.parameter_experiment_name as string) || 'Experiment';

  return (
    <Link
      href={experimentHref(testRun.experiment_id, version)}
      target="_blank"
      rel="noopener noreferrer"
      style={{ textDecoration: 'none' }}
    >
      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          gap: 0.5,
          mt: 1,
          '&:hover': {
            '& .experiment-name': {
              color: 'primary.main',
              textDecoration: 'underline',
            },
          },
        }}
      >
        <BiotechIcon sx={{ fontSize: rem(16), color: 'text.secondary' }} />
        <Typography
          variant="body2"
          className="experiment-name"
          sx={{
            transition: 'color 0.2s',
            color: 'text.secondary',
            fontWeight: 400,
          }}
        >
          {experimentName}
        </Typography>
        {version && (
          <Chip label={shortVersion(version)} size="small" variant="outlined" />
        )}
      </Box>
    </Link>
  );
}
