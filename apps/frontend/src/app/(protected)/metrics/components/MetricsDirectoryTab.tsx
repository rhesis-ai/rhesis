'use client';

import * as React from 'react';
import Typography from '@mui/material/Typography';
import Box from '@mui/material/Box';
import LinearProgress from '@mui/material/LinearProgress';
import TablePagination from '@mui/material/TablePagination';
import GridToolbar, {
  PrimarySegmentedPills,
  directoryToolbarProps,
} from '@/components/common/GridToolbar';
import { useRouter, useSearchParams } from 'next/navigation';
import { useCodeRunnerEnabled } from '@/contexts/FeaturesContext';
import { CODE_METRICS_DOCS } from './CodeContract';
import { useSession } from 'next-auth/react';
import { useNotifications } from '@/components/common/NotificationContext';
import { DeleteModal } from '@/components/common/DeleteModal';
import SelectRequirementsDialog from '@/components/common/SelectRequirementsDialog';
import SortMenu from '@/components/common/SortMenu';
import MetricFilterDrawer from './MetricFilterDrawer';
import { PageLayout } from '@/components/layout/PageLayout';
import EntityEmptyState from '@/components/common/EntityEmptyState';
import { getEntityEmptyStateEnrichment } from '@/constants/entity-empty-state-env';
import { Fab, FabAddIcon, FabGroup } from '@/components/common/Fab';
import { InsertChartIcon, SearchIcon } from '@/components/icons';
import MetricCard, { MetricCardPlaceholders } from './MetricCard';
import {
  CachedContent,
  SkeletonMode,
  useSkeletonMode,
} from '@/components/loading/SkeletonMode';
import Menu from '@mui/material/Menu';
import MenuItem from '@mui/material/MenuItem';
import { MetricsClient } from '@/utils/api-client/metrics-client';
import {
  MetricDetail,
  type MetricTargetChoice,
} from '@/utils/api-client/interfaces/metric';
import type { UUID } from 'crypto';
import { Can, can, useCan } from '@/components/common/Can';
import { Capability } from '@/constants/capabilities';
import { isAuthenticated } from '@/hooks/useIsAuthenticated';
import {
  METRIC_SORT_OPTIONS,
  OWASP_METRIC_FILTER_VALUE,
  OWASP_METRIC_TAG_NAME,
  backendLabel,
  orderBackends,
  type MetricSort,
} from './list';
import { PAGE_HEADERS } from '@/constants/page-headers';
import { getMetricTarget } from '@/utils/metric-targets';
import { METRIC_TYPES, METRIC_TYPE_LABELS } from '@/constants/metric-types';
import { showsPagination } from '@/constants/pagination';
import type { SavedTarget } from '@/utils/api-client/interfaces/saved-target';
export interface FilterState {
  search: string;
  backend: string[];
  type: string[];
  scoreType: string[];
  target: string[];
  /** Saved target ids: metrics that follow one of them. */
  savedTarget: string[];
  requirement: string;
}

export interface FilterOptions {
  backend: { type_value: string }[];
  type: { type_value: string; description: string }[];
  scoreType: { value: string; label: string }[];
  /** Target `on` values with their registry labels. */
  target: { value: string; label: string }[];
  /** The project's saved targets. */
  savedTarget: SavedTarget[];
  requirement: { id: string; name: string }[];
}

interface MetricsDirectoryTabProps {
  organizationId: UUID;
  metrics: MetricDetail[];
  totalCount: number;
  page: number;
  rowsPerPage: number;
  onPageChange: (page: number) => void;
  onRowsPerPageChange: (size: number) => void;
  onRefresh: () => void;
  filters: FilterState;
  filterOptions: FilterOptions;
  /** `GET /metrics/targets`, for each card's target line. */
  targetChoices?: MetricTargetChoice[];
  isLoading: boolean;
  error: string | null;
  setFilters: React.Dispatch<React.SetStateAction<FilterState>>;
  sort: MetricSort;
  onSortChange: (sort: MetricSort) => void;
  setMetrics: React.Dispatch<React.SetStateAction<MetricDetail[]>>;
  assignMode?: boolean;
  /** In a loading view, `metrics` are an earlier visit's, drawn for real. */
  fromCache?: boolean;
}

// Add type guard function
function isValidMetricType(
  type: string | undefined
): type is 'custom-prompt' | 'api-call' | 'custom-code' | 'grading' {
  return (
    type === 'custom-prompt' ||
    type === 'api-call' ||
    type === 'custom-code' ||
    type === 'grading'
  );
}

// Read off the metric rather than a separately-fetched requirements list: while
// such a fetch is in flight every metric looks unassigned, which blanks the
// badges and offers delete on metrics that are in use.
function getAssignedRequirementNames(metric: MetricDetail): string[] {
  return (metric.requirements ?? [])
    .map(requirement => requirement.name ?? '')
    .filter(name => name.trim() !== '');
}

export default function MetricsDirectoryTab({
  organizationId: _organizationId,
  metrics,
  totalCount,
  page,
  rowsPerPage,
  onPageChange,
  onRowsPerPageChange,
  onRefresh,
  filters,
  filterOptions,
  targetChoices,
  isLoading,
  error,
  setFilters,
  sort,
  onSortChange,
  setMetrics,
  assignMode = false,
  fromCache = false,
}: MetricsDirectoryTabProps) {
  const router = useRouter();
  const codeRunnerEnabled = useCodeRunnerEnabled();
  const searchParams = useSearchParams();
  const notifications = useNotifications();
  const { status } = useSession();
  const canCreate = useCan(Capability.Metric.CREATE);
  // As the route's loading view, and again when a client-side load lands with
  // nothing cached: cards drawn as placeholders, no empty states, unless an
  // earlier visit's metrics are cached.
  const skeleton = useSkeletonMode();
  const loadingView =
    skeleton || (isLoading && metrics.length === 0 && totalCount === 0);
  const placeholders = loadingView && !fromCache;

  // Dialog state
  const [assignDialogOpen, setAssignDialogOpen] = React.useState(false);
  const [selectedMetric, setSelectedMetric] =
    React.useState<MetricDetail | null>(null);
  const [createAnchorEl, setCreateAnchorEl] =
    React.useState<null | HTMLElement>(null);
  const createMenuOpen = Boolean(createAnchorEl);
  const [deleteMetricDialogOpen, setDeleteMetricDialogOpen] =
    React.useState(false);
  const [metricToDeleteCompletely, setMetricToDeleteCompletely] =
    React.useState<{ id: string; name: string } | null>(null);
  const [isDeletingMetric, setIsDeletingMetric] = React.useState(false);

  // Advanced filters drawer state
  const [filterDrawerOpen, setFilterDrawerOpen] = React.useState(false);

  // Filter handlers — parent resets page to 0 when filters change
  const handleFilterChange = (
    filterType: keyof FilterState,
    value: string | string[]
  ) => {
    setFilters(prev => ({
      ...prev,
      [filterType]: value,
    }));
  };

  // The backend pills are single-select; an old link may carry several, so
  // keep the first, the one the pills show as selected.
  React.useEffect(() => {
    if (filters.backend.length > 1) {
      setFilters(prev => ({ ...prev, backend: prev.backend.slice(0, 1) }));
    }
  }, [filters.backend, setFilters]);

  // Count active advanced filters
  const requirementStr =
    typeof filters.requirement === 'string' ? filters.requirement : '';
  const activeAdvancedFilterCount =
    filters.type.length +
    filters.scoreType.length +
    filters.target.length +
    filters.savedTarget.length +
    (requirementStr.trim() !== '' ? 1 : 0);

  // True empty = server returned zero results and no filters are active
  const isTrueEmpty =
    !placeholders &&
    totalCount === 0 &&
    !filters.search &&
    filters.backend.length === 0 &&
    activeAdvancedFilterCount === 0;

  const isFilteredEmpty = !placeholders && totalCount === 0 && !isTrueEmpty;

  const clearFilters = () => {
    setFilters({
      search: '',
      backend: [],
      type: [],
      scoreType: [],
      target: [],
      savedTarget: [],
      requirement: '',
    });
  };

  const handleAssignMetricToRequirement = async (
    requirementId: string,
    metricId: string,
    requirementName: string
  ) => {
    try {
      const metricClient = new MetricsClient();

      await metricClient.addRequirementToMetric(
        metricId as UUID,
        requirementId as UUID
      );

      setMetrics(prevMetrics =>
        prevMetrics.map(metric => {
          if (metric.id !== metricId) return metric;
          const currentRequirements = metric.requirements ?? [];
          if (currentRequirements.some(r => r.id === requirementId))
            return metric;
          return {
            ...metric,
            requirements: [
              ...currentRequirements,
              { id: requirementId as UUID, name: requirementName },
            ],
          };
        })
      );

      notifications.show('Successfully assigned metric to requirement', {
        severity: 'success',
        autoHideDuration: 4000,
      });
    } catch (_err) {
      notifications.show('Failed to assign metric to requirement', {
        severity: 'error',
        autoHideDuration: 4000,
      });
    }
  };

  const handleAssignMetric = (requirementId: UUID, requirementName: string) => {
    if (selectedMetric) {
      handleAssignMetricToRequirement(
        requirementId as string,
        selectedMetric.id,
        requirementName
      );
    }
    setAssignDialogOpen(false);
    setSelectedMetric(null);

    // Clear assignMode param from URL if present
    if (assignMode) {
      const params = new URLSearchParams(searchParams.toString());
      params.delete('assignMode');
      router.replace(`/metrics?${params.toString()}`, { scroll: false });
    }
  };

  // Function to delete a metric
  const handleDeleteMetric = async (metricId: string, metricName: string) => {
    setMetricToDeleteCompletely({ id: metricId, name: metricName });
    setDeleteMetricDialogOpen(true);
  };

  const handleConfirmDeleteMetric = async () => {
    if (!isAuthenticated(status) || !metricToDeleteCompletely) return;

    try {
      setIsDeletingMetric(true);
      const metricClient = new MetricsClient();
      await metricClient.deleteMetric(metricToDeleteCompletely.id as UUID);

      onRefresh();

      notifications.show('Metric deleted successfully', {
        severity: 'success',
        autoHideDuration: 4000,
      });
    } catch (_err) {
      notifications.show('Failed to delete metric', {
        severity: 'error',
        autoHideDuration: 4000,
      });
    } finally {
      setIsDeletingMetric(false);
      setDeleteMetricDialogOpen(false);
      setMetricToDeleteCompletely(null);
    }
  };

  const handleCancelDeleteMetric = () => {
    setDeleteMetricDialogOpen(false);
    setMetricToDeleteCompletely(null);
  };

  if (error && metrics.length === 0) {
    return (
      <PageLayout title={PAGE_HEADERS.metrics.title} breadcrumbs={[]}>
        <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}>
          <Typography color="error">{error}</Typography>
        </Box>
      </PageLayout>
    );
  }

  const content = (
    <PageLayout
      title={PAGE_HEADERS.metrics.title}
      description={PAGE_HEADERS.metrics.description}
      breadcrumbs={[]}
      actions={
        <FabGroup>
          <Can capability={Capability.Metric.CREATE}>
            <Fab
              icon={<FabAddIcon />}
              tooltip="Create metric"
              aria-label="Create metric"
              onClick={e => setCreateAnchorEl(e.currentTarget)}
            />
          </Can>
          <Menu
            anchorEl={createAnchorEl}
            open={createMenuOpen}
            onClose={() => setCreateAnchorEl(null)}
            anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
            transformOrigin={{ vertical: 'top', horizontal: 'right' }}
          >
            <MenuItem
              onClick={() => {
                setCreateAnchorEl(null);
                router.push(`/metrics/new?type=${METRIC_TYPES.CUSTOM_PROMPT}`);
              }}
            >
              {METRIC_TYPE_LABELS[METRIC_TYPES.CUSTOM_PROMPT]}
            </MenuItem>
            <MenuItem
              onClick={() => {
                setCreateAnchorEl(null);
                router.push(`/metrics/new?type=${METRIC_TYPES.RULE}`);
              }}
            >
              {METRIC_TYPE_LABELS[METRIC_TYPES.RULE]}
            </MenuItem>
            <MenuItem
              onClick={() => {
                setCreateAnchorEl(null);
                if (codeRunnerEnabled) {
                  router.push(`/metrics/new?type=${METRIC_TYPES.CUSTOM_CODE}`);
                  return;
                }
                // Without a runner, code still runs from the user's own process.
                window.open(CODE_METRICS_DOCS, '_blank', 'noopener,noreferrer');
              }}
            >
              {METRIC_TYPE_LABELS[METRIC_TYPES.CUSTOM_CODE]}
            </MenuItem>
          </Menu>
        </FabGroup>
      }
    >
      <CachedContent active={loadingView && fromCache}>
        {isTrueEmpty ? (
          <EntityEmptyState
            card
            icon={InsertChartIcon}
            title="No metrics yet"
            description="Create your first metric to measure requirements and evaluate whether your AI applications meet requirements."
            actionLabel={canCreate ? 'Create metric' : undefined}
            onAction={
              canCreate ? e => setCreateAnchorEl(e.currentTarget) : undefined
            }
            enrichment={getEntityEmptyStateEnrichment('metrics')}
          />
        ) : (
          <>
            <GridToolbar
              searchQuery={filters.search}
              onSearchChange={value => handleFilterChange('search', value)}
              searchPlaceholder="Search metrics..."
              onFilterClick={() => setFilterDrawerOpen(true)}
              hasActiveFilters={activeAdvancedFilterCount > 0}
              activeFilterCount={activeAdvancedFilterCount}
              {...directoryToolbarProps}
              middleContent={
                <PrimarySegmentedPills
                  mode="single"
                  tabs={[
                    { value: '', label: 'All' },
                    ...orderBackends(
                      filterOptions.backend.map(o => o.type_value)
                    ).map(backend => ({
                      value: backend.toLowerCase(),
                      label: backendLabel(backend),
                    })),
                    {
                      value: OWASP_METRIC_FILTER_VALUE,
                      label: OWASP_METRIC_TAG_NAME,
                    },
                  ]}
                  activeValue={filters.backend[0] ?? ''}
                  onSingleChange={value =>
                    handleFilterChange('backend', value ? [value] : [])
                  }
                />
              }
              rightContent={
                <SortMenu
                  value={sort}
                  options={METRIC_SORT_OPTIONS}
                  onChange={onSortChange}
                />
              }
            />

            {/* Advanced Filters Drawer */}
            <MetricFilterDrawer
              open={filterDrawerOpen}
              onClose={() => setFilterDrawerOpen(false)}
              filters={{
                type: filters.type,
                scoreType: filters.scoreType,
                target: filters.target,
                savedTarget: filters.savedTarget,
                requirement:
                  typeof filters.requirement === 'string'
                    ? filters.requirement
                    : '',
              }}
              filterOptions={{
                type: filterOptions.type,
                scoreType: filterOptions.scoreType,
                target: filterOptions.target,
                savedTarget: filterOptions.savedTarget,
                requirement: filterOptions.requirement,
              }}
              onApply={drawerFilters => {
                setFilters(prev => ({
                  ...prev,
                  type: drawerFilters.type,
                  scoreType: drawerFilters.scoreType,
                  target: drawerFilters.target,
                  savedTarget: drawerFilters.savedTarget,
                  requirement: drawerFilters.requirement,
                }));
              }}
            />

            {/* Subtle loading indicator for subsequent fetches — always
              mounted so its height never shifts the grid below */}
            <LinearProgress
              aria-label="Loading metrics"
              sx={{
                mb: 1,
                borderRadius: theme => theme.shape.borderRadius,
                visibility: isLoading ? 'visible' : 'hidden',
              }}
            />

            {/* Metrics grid */}
            {isFilteredEmpty ? (
              <EntityEmptyState
                icon={SearchIcon}
                title="No metrics match your filters"
                description="Try adjusting your search or filters to find what you're looking for."
                actionLabel="Reset filters"
                onAction={clearFilters}
              />
            ) : (
              <Box
                sx={theme => ({
                  display: 'grid',
                  gridTemplateColumns: {
                    xs: '1fr',
                    sm: '1fr 1fr',
                    md: 'repeat(3, 1fr)',
                  },
                  gap: theme.spacing(3),
                  mb: 4,
                })}
              >
                {placeholders && <MetricCardPlaceholders />}
                {metrics.map(metric => {
                  const requirementNames = getAssignedRequirementNames(metric);
                  const hasAssignedRequirements =
                    Array.isArray(metric.requirements) &&
                    metric.requirements.length > 0;

                  const backendType =
                    metric.backend_type?.type_value?.toLowerCase();

                  return (
                    <MetricCard
                      key={metric.id}
                      type={
                        isValidMetricType(metric.metric_type?.type_value)
                          ? metric.metric_type.type_value
                          : undefined
                      }
                      title={metric.name}
                      description={metric.description}
                      backend={metric.backend_type?.type_value}
                      metricType={metric.metric_type?.type_value}
                      scoreType={metric.score_type}
                      target={getMetricTarget(metric) ?? undefined}
                      targetSummary={metric.target_summary_short}
                      targetSummaryFull={metric.target_summary}
                      targetChoices={targetChoices}
                      savedTarget={metric.saved_target ?? undefined}
                      metricId={metric.id}
                      usedIn={requirementNames}
                      tuningCases={
                        backendType === 'custom'
                          ? (metric.tuning_cases_count ?? undefined)
                          : undefined
                      }
                      showUsage={true}
                      onClick={
                        assignMode
                          ? () => {
                              setSelectedMetric(metric);
                              setAssignDialogOpen(true);
                            }
                          : () => router.push(`/metrics/${metric.id}`)
                      }
                      onDelete={
                        can(metric, Capability.Metric.DELETE) &&
                        !hasAssignedRequirements &&
                        metric.backend_type?.type_value?.toLowerCase() ===
                          'custom'
                          ? () => handleDeleteMetric(metric.id, metric.name)
                          : undefined
                      }
                    />
                  );
                })}
              </Box>
            )}
            {showsPagination(totalCount, page) && (
              <TablePagination
                component="div"
                count={totalCount}
                page={page}
                onPageChange={(_event, newPage) => onPageChange(newPage)}
                rowsPerPage={rowsPerPage}
                onRowsPerPageChange={event => {
                  onRowsPerPageChange(parseInt(event.target.value, 10));
                }}
                rowsPerPageOptions={[25, 50, 100]}
                labelRowsPerPage="Metrics per page:"
                sx={{ mb: 2 }}
              />
            )}
            {/* Dialogs */}
            <DeleteModal
              open={deleteMetricDialogOpen}
              onClose={handleCancelDeleteMetric}
              onConfirm={handleConfirmDeleteMetric}
              isLoading={isDeletingMetric}
              itemType="metric"
              itemName={metricToDeleteCompletely?.name}
            />
            <SelectRequirementsDialog
              open={assignDialogOpen}
              onClose={() => {
                setAssignDialogOpen(false);
                setSelectedMetric(null);
              }}
              onSelect={handleAssignMetric}
              excludeRequirementIds={(selectedMetric?.requirements ?? []).map(
                r => r.id
              )}
            />
          </>
        )}
      </CachedContent>
    </PageLayout>
  );

  return <SkeletonMode active={loadingView}>{content}</SkeletonMode>;
}
