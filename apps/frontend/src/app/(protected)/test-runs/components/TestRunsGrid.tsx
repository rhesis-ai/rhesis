'use client';

import { plannedTests } from '@/utils/test-run-utils';
import React, { useState, useCallback, useMemo } from 'react';
import { useRouter } from 'next/navigation';
import { GridColDef } from '@mui/x-data-grid';
import { Typography, Box, Avatar, Chip, Tooltip } from '@mui/material';
import PersonIcon from '@mui/icons-material/Person';
import StopCircleOutlinedIcon from '@mui/icons-material/StopCircleOutlined';
import RateReviewOutlinedIcon from '@mui/icons-material/RateReviewOutlined';
import EntityGrid, {
  type EntityGridDrawerAdapter,
  type EntityGridFilterState,
} from '@/components/common/EntityGrid';
import GridBadge from '@/components/common/GridBadge';
import TagLabel from '@/components/common/Tag';
import { DeleteModal } from '@/components/common/DeleteModal';
import EntityEmptyState from '@/components/common/EntityEmptyState';
import { getEntityEmptyStateEnrichment } from '@/constants/entity-empty-state-env';
import { ChatIcon, DescriptionIcon, PlayArrowIcon } from '@/components/icons';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import { useNotifications } from '@/components/common/NotificationContext';
import { NotificationSection } from '@/constants/notifications';
import { TestRun, TestRunDetail } from '@/utils/api-client/interfaces/test-run';
import type { TestRunBatchSummary } from '@/utils/api-client/interfaces/test-run-batch';
import { can } from '@/utils/affordances';
import { Capability } from '@/constants/capabilities';
import { Tag } from '@/utils/api-client/interfaces/tag';
import type { BulkDeleteActionsState } from '@/hooks/useBulkDelete';
import { asVersionInfo, summarizeVersionInfo } from '@/utils/version-info';
import { testRunsList } from './list';
import TestRunFilterDrawer, {
  type TestRunFilters,
  EMPTY_TEST_RUN_FILTERS,
  countActiveTestRunFilters,
} from './TestRunFilterDrawer';
import { runPassRate } from '@/constants/outcomes';
import { formatDate } from '@/utils/date';
import { useCurrency } from '@/contexts/CurrencyContext';
import { usageColumns, USAGE_COLUMNS_HIDDEN_BY_DEFAULT } from './usage-columns';
import { rem } from '@/styles/theme-constants';
import { batchHref, batchTitle } from '@/utils/test-run-batch';
import RunNameCell, {
  BatchNameCell,
  developmentOf,
  scheduleOf,
} from './RunNameCell';
import RenameBatchDrawer from './RenameBatchDrawer';
import {
  BatchExperimentsCell,
  BatchTestSetsCell,
  BatchTypesCell,
  batchSetNames,
  batchSetTypes,
  compactChipSx,
  experimentLabel,
} from './batch-cells';

interface TestRunsGridProps {
  canCreate?: boolean;
  onCreateClick?: () => void;
  onBulkActionsChange?: (actions: BulkDeleteActionsState) => void;
  /** Bumped by the page after a cancel succeeds, to trigger a re-fetch. */
  refreshTrigger?: number;
  /** Server-fetched first page — when present, skips the initial client fetch. */
  initialData?: TestRunDetail[];
  initialTotalCount?: number;
}

function formatAnnotationTooltip(annotated: number, corrected: number): string {
  const label = `${annotated} test${annotated === 1 ? '' : 's'} annotated`;
  return corrected > 0 ? `${label} · ${corrected} corrected` : label;
}

const STATUS_TABS = [
  { label: 'All', value: 'all' },
  { label: 'In Progress', value: 'Progress' },
  { label: 'Completed', value: 'Completed' },
  { label: 'Partial', value: 'Partial' },
  { label: 'Failed', value: 'Failed' },
];

function toFilters(state: EntityGridFilterState<TestRunFilters>) {
  return {
    search: state.search,
    status: state.pill,
    testSet: state.drawer.testSet,
    endpoint: state.drawer.endpoint,
    executor: state.drawer.executor,
    tag: state.drawer.tag,
    tagsPresence: state.drawer.tags,
    commentsPresence: state.drawer.comments,
    tasksPresence: state.drawer.tasks,
    runKind: state.drawer.runKind,
    source: state.drawer.source ?? 'all',
    annotations: state.drawer.annotations ?? 'all',
  };
}

const drawerAdapter: EntityGridDrawerAdapter<TestRunFilters> = {
  empty: EMPTY_TEST_RUN_FILTERS,
  countActive: countActiveTestRunFilters,
  render: props => (
    <TestRunFilterDrawer
      open={props.open}
      onClose={props.onClose}
      filters={props.filters}
      onApply={props.onApply}
    />
  ),
};

function isCancellableRun(row: Record<string, unknown>): boolean {
  // A batch row is its first run; cancelling here would stop only that one.
  if (row.batch) return false;
  const statusName = (
    (row.status as { name?: string } | undefined)?.name ?? ''
  ).toLowerCase();
  return statusName === 'queued' || statusName === 'progress';
}

export default function TestRunsGrid({
  canCreate,
  onCreateClick,
  onBulkActionsChange,
  refreshTrigger,
  initialData,
  initialTotalCount,
}: TestRunsGridProps) {
  const notifications = useNotifications();
  const router = useRouter();
  const [renaming, setRenaming] = useState<TestRunBatchSummary | null>(null);

  const [pendingCancelId, setPendingCancelId] = useState<string | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);

  const handleCancelClose = useCallback(() => {
    setPendingCancelId(null);
  }, []);

  const makeCancelConfirm = useCallback(
    (refresh: () => void) => async () => {
      if (!pendingCancelId) return;
      try {
        setIsCancelling(true);
        await new ApiClientFactory()
          .getTestRunsClient()
          .cancelTestRun(pendingCancelId);
        notifications.show('Successfully cancelled test run', {
          severity: 'success',
        });
        refresh();
      } catch {
        notifications.show('Failed to cancel test run', { severity: 'error' });
      } finally {
        setIsCancelling(false);
        setPendingCancelId(null);
      }
    },
    [pendingCancelId, notifications]
  );

  const { format: money, alternativesTitle } = useCurrency();

  const extraRowActions = useMemo(
    () => [
      {
        key: 'cancel',
        icon: StopCircleOutlinedIcon,
        tooltip: 'Cancel',
        onClick: (id: string) => setPendingCancelId(id),
        can: isCancellableRun,
      },
    ],
    []
  );

  const columns: GridColDef[] = useMemo(
    () => [
      {
        field: 'name',
        headerName: 'Name',
        flex: 1.8,
        // Room for the name plus the small mark saying where the run came from.
        minWidth: 200,
        filterable: true,
        valueGetter: (_, row: TestRunDetail) =>
          row.batch ? batchTitle(row.batch) : row.name || '',
        renderCell: params =>
          params.row.batch ? (
            <BatchNameCell batch={params.row.batch} />
          ) : (
            <RunNameCell
              name={params.row.name || ''}
              schedule={scheduleOf(params.row)}
              development={developmentOf(params.row)}
            />
          ),
      },
      {
        field: 'test_configuration.test_set.name',
        headerName: 'Test Sets',
        flex: 1.6,
        // Room for a set name beside a batch's "+N".
        minWidth: 150,
        filterable: true,
        valueGetter: (_, row: TestRunDetail) =>
          row.batch
            ? batchSetNames(row.batch).join(', ')
            : row.test_configuration?.test_set?.name || '',
        renderCell: params =>
          params.row.batch ? (
            <BatchTestSetsCell batch={params.row.batch} />
          ) : (
            params.value
          ),
      },
      {
        field: 'test_configuration.endpoint.name',
        headerName: 'Endpoint',
        flex: 1.6,
        minWidth: 100,
        filterable: true,
        valueGetter: (_, row) => {
          const endpoint = row.test_configuration?.endpoint;
          return endpoint?.name || '';
        },
      },
      {
        field: 'total_tests',
        headerName: 'Total Tests',
        flex: 1.1,
        minWidth: 80,
        align: 'right',
        headerAlign: 'right',
        valueGetter: (_, row: TestRunDetail) =>
          row.batch?.totals.total_tests ?? plannedTests(row.attributes),
      },
      {
        field: 'pass_rate',
        headerName: 'Pass Rate',
        flex: 1.1,
        minWidth: 90,
        align: 'right',
        headerAlign: 'right',
        sortable: false,
        filterable: false,
        valueGetter: (_, row) => runPassRate(row.stats),
        renderCell: params => {
          const value = params.value as number | null;
          if (value === null || value === undefined) {
            return (
              <Typography variant="body2" color="text.secondary">
                —
              </Typography>
            );
          }
          return <Typography variant="body2">{value.toFixed(1)}%</Typography>;
        },
      },
      {
        field: 'status',
        headerName: 'Status',
        width: 120,
        flex: 0,
        minWidth: 90,
        renderCell: params => {
          const status = params.row.batch?.status ?? params.row.status?.name;
          if (!status) return null;

          return <GridBadge label={status} />;
        },
      },
      {
        field: 'test_set_type',
        headerName: 'Type',
        // Room for a badge and a "+1", for a batch whose sets have both types.
        width: 150,
        flex: 0,
        minWidth: 90,
        filterable: true,
        valueGetter: (_, row: TestRunDetail) =>
          row.batch
            ? batchSetTypes(row.batch).join(', ')
            : row.test_configuration?.test_set?.test_set_type?.type_value || '',
        renderCell: params => {
          if (params.row.batch) {
            return <BatchTypesCell batch={params.row.batch} />;
          }
          return params.value ? (
            <GridBadge label={params.value as string} />
          ) : null;
        },
      },
      {
        field: 'experiment',
        headerName: 'Experiment',
        flex: 1,
        sortable: false,
        filterable: false,
        valueGetter: (_, row: TestRunDetail) => {
          if (row.batch) {
            return (row.batch.experiments ?? [])
              .map(experimentLabel)
              .join(', ');
          }
          if (!row.experiment_id) return '';
          return experimentLabel({
            experiment_id: row.experiment_id,
            name: row.attributes?.parameter_experiment_name as string,
            version: row.attributes?.parameter_version as string,
          });
        },
        renderCell: params => {
          if (params.row.batch) {
            return <BatchExperimentsCell batch={params.row.batch} />;
          }
          if (!params.row.experiment_id) return null;
          const name =
            (params.row.attributes?.parameter_experiment_name as string) ||
            undefined;
          const version = params.row.attributes?.parameter_version as
            | string
            | undefined;

          if (!name && !version) return null;

          return (
            <Box
              sx={{
                display: 'flex',
                alignItems: 'center',
                gap: 0.5,
              }}
            >
              {name && (
                <Typography
                  variant="body2"
                  sx={{ fontSize: theme => theme.typography.body2.fontSize }}
                  noWrap
                >
                  {name}
                </Typography>
              )}
              {version && (
                <Chip
                  label={version}
                  size="small"
                  variant="outlined"
                  sx={compactChipSx}
                />
              )}
            </Box>
          );
        },
      },
      {
        field: 'version_info',
        headerName: 'Version Information',
        flex: 1.2,
        minWidth: 170,
        // The value lives inside a JSONB blob, so there is no OData path to sort or filter on.
        sortable: false,
        filterable: false,
        valueGetter: (_, row) => {
          const info = row.batch
            ? null
            : asVersionInfo(row.attributes?.version_info);
          if (!info) return '';
          return summarizeVersionInfo(info)
            .map(entry => `${entry.key}=${entry.display}`)
            .join(' ');
        },
        renderCell: params => {
          if (params.row.batch) return null;
          const info = asVersionInfo(params.row.attributes?.version_info);
          if (!info) return null;
          const entries = summarizeVersionInfo(info);
          const shown = entries.slice(0, 2);
          const overflow = entries.length - shown.length;

          return (
            <Tooltip
              title={
                <Box
                  component="pre"
                  sx={{
                    m: 0,
                    fontSize: theme => theme.typography.caption.fontSize,
                  }}
                >
                  {JSON.stringify(info, null, 2)}
                </Box>
              }
            >
              <Box
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 0.5,
                  overflow: 'hidden',
                }}
              >
                {shown.map(entry => (
                  <Chip
                    key={entry.key}
                    label={`${entry.key}: ${entry.display}`}
                    size="small"
                    variant="outlined"
                    sx={compactChipSx}
                  />
                ))}
                {overflow > 0 && (
                  <Chip
                    label={`+${overflow}`}
                    size="small"
                    variant="outlined"
                    sx={compactChipSx}
                  />
                )}
              </Box>
            </Tooltip>
          );
        },
      },
      {
        field: 'user.name',
        headerName: 'Executor',
        flex: 1.6,
        minWidth: 120,
        filterable: true,
        valueGetter: (_, row) => {
          const executor = row.user;
          if (!executor) return '';
          return (
            executor.name ||
            `${executor.given_name || ''} ${executor.family_name || ''}`.trim() ||
            executor.email
          );
        },
        renderCell: params => {
          const executor = params.row.user;
          if (!executor) return null;

          const displayName =
            executor.name ||
            `${executor.given_name || ''} ${executor.family_name || ''}`.trim() ||
            executor.email;

          return (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
              <Avatar src={executor.picture} sx={{ width: 24, height: 24 }}>
                <PersonIcon />
              </Avatar>
              <Typography variant="body2">{displayName}</Typography>
            </Box>
          );
        },
      },
      {
        field: 'created_at',
        headerName: 'Created',
        flex: 1.2,
        minWidth: 140,
        filterable: false,
        renderCell: params => (
          <Typography variant="body2" color="text.secondary">
            {formatDate(params.row.created_at)}
          </Typography>
        ),
      },
      ...usageColumns(money, alternativesTitle),
      {
        field: 'counts.annotated_tests',
        headerName: 'Annotations',
        flex: 1,
        minWidth: 80,
        filterable: false,
        valueGetter: (_, row) => row.counts?.annotated_tests ?? 0,
        renderCell: params => {
          const annotated = params.row.counts?.annotated_tests || 0;
          if (annotated === 0) return null;

          const corrected = params.row.counts?.corrected_tests || 0;
          const iconColor = corrected > 0 ? 'primary.dark' : 'text.secondary';

          return (
            <Tooltip title={formatAnnotationTooltip(annotated, corrected)}>
              <Box
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 0.5,
                  width: '100%',
                }}
              >
                <RateReviewOutlinedIcon
                  fontSize="small"
                  sx={{ color: iconColor }}
                />
                <Typography variant="body2">{annotated}</Typography>
              </Box>
            </Tooltip>
          );
        },
      },
      {
        field: 'counts.comments',
        headerName: 'Comments',
        flex: 1,
        minWidth: 80,
        sortable: true,
        filterable: false,
        valueGetter: (_, row) => row.counts?.comments ?? 0,
        renderCell: params => {
          const count = params.row.counts?.comments || 0;
          if (count === 0) return null;
          return (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
              <ChatIcon sx={{ fontSize: rem(16), color: 'text.secondary' }} />
              <Typography variant="body2">{count}</Typography>
            </Box>
          );
        },
      },
      {
        field: 'counts.tasks',
        headerName: 'Tasks',
        flex: 1,
        minWidth: 80,
        sortable: true,
        filterable: false,
        valueGetter: (_, row) => row.counts?.tasks ?? 0,
        renderCell: params => {
          const count = params.row.counts?.tasks || 0;
          if (count === 0) return null;
          return (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
              <DescriptionIcon
                sx={{ fontSize: rem(16), color: 'text.secondary' }}
              />
              <Typography variant="body2">{count}</Typography>
            </Box>
          );
        },
      },
      {
        field: 'tags',
        headerName: 'Tags',
        flex: 1.8,
        minWidth: 140,
        sortable: true,
        filterable: true,
        valueGetter: (_, row) =>
          row.tags?.filter((tag: Tag) => tag && tag.id && tag.name).length ?? 0,
        renderCell: params => {
          const testRun = params.row as TestRunDetail;
          if (!testRun.tags || testRun.tags.length === 0) {
            return null;
          }

          return (
            <Box
              sx={{
                display: 'flex',
                gap: 0.5,
                flexWrap: 'nowrap',
                overflow: 'hidden',
              }}
            >
              {testRun.tags
                .filter((tag: Tag) => tag && tag.id && tag.name)
                .slice(0, 2)
                .map((tag: Tag) => (
                  <TagLabel key={tag.id} label={tag.name} />
                ))}
              {testRun.tags.filter((tag: Tag) => tag && tag.id && tag.name)
                .length > 2 && (
                <TagLabel
                  label={`+${testRun.tags.filter((tag: Tag) => tag && tag.id && tag.name).length - 2}`}
                />
              )}
            </Box>
          );
        },
      },
    ],
    // Rebuilt when the currency changes, so the cost columns reformat.
    [money, alternativesTitle]
  );

  return (
    <EntityGrid<TestRunDetail, typeof testRunsList.filters, TestRunFilters>
      descriptor={testRunsList}
      columns={columns}
      toFilters={toFilters}
      emptyState={
        <EntityEmptyState
          card
          icon={PlayArrowIcon}
          title="No test runs yet"
          description="Execute a test set against an AI endpoint to start your first test run. Test runs measure quality, safety, and reliability of your AI endpoints."
          actionLabel={canCreate ? 'Create test run' : undefined}
          onAction={canCreate ? onCreateClick : undefined}
          enrichment={getEntityEmptyStateEnrichment('test-runs')}
        />
      }
      initialData={initialData}
      initialTotalCount={initialTotalCount}
      refreshTrigger={refreshTrigger}
      searchPlaceholder="Search test runs…"
      pills={{ tabs: STATUS_TABS }}
      drawer={drawerAdapter}
      selectionLabel="Select test runs"
      getRowUrl={row =>
        row.batch ? batchHref(row.batch.batch_id) : `/test-runs/${row.id}`
      }
      highlightSection={NotificationSection.TEST_RUNS}
      editAction={{
        onClick: (id: string, row: TestRunDetail) =>
          row.batch ? setRenaming(row.batch) : router.push(`/test-runs/${id}`),
        can: (row: TestRunDetail) =>
          can(row as TestRun, Capability.TestRun.UPDATE),
      }}
      extraRowActions={extraRowActions}
      rowActionsWidth={112}
      onBulkActionsChange={onBulkActionsChange}
      storageKey="test-runs-grid-v4"
      initialState={{
        columns: {
          columnVisibilityModel: {
            ...USAGE_COLUMNS_HIDDEN_BY_DEFAULT,
            experiment: false,
            version_info: false,
          },
        },
      }}
      pageSizeOptions={[10, 25, 50]}
      renderSelectionExtras={ctx => (
        <>
          {renaming && (
            <RenameBatchDrawer
              batchId={renaming.batch_id}
              currentName={batchTitle(renaming)}
              open
              onClose={() => setRenaming(null)}
              onRenamed={() => ctx.refresh()}
            />
          )}
          <DeleteModal
            open={pendingCancelId !== null}
            onClose={handleCancelClose}
            onConfirm={makeCancelConfirm(ctx.refresh)}
            isLoading={isCancelling}
            title="Cancel Test Run"
            message="Are you sure you want to cancel this test run? It will be stopped and marked as Cancelled."
            itemType="test run"
            confirmButtonText={isCancelling ? 'Cancelling...' : 'Cancel Run'}
            cancelButtonText="Keep Running"
          />
        </>
      )}
    />
  );
}
