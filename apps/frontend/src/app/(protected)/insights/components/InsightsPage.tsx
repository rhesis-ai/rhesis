'use client';

import React, { useState, useCallback, useMemo, useEffect } from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Typography,
} from '@mui/material';
import DetailTabNav from '@/components/common/DetailTabNav';
import { useDetailTabNav } from '@/hooks/useDetailTabNav';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { useOnboarding } from '@/contexts/OnboardingContext';
import { useEndpoints } from '@/hooks/useEndpoints';
import { usePageAuthGate } from '@/hooks/usePageAuthGate';
import { Capability } from '@/constants/capabilities';
import { onboardingStatusKeys } from '@/constants/query-keys';
import { useUserScope } from '@/hooks/useIsAuthenticated';
import { PageLayout } from '@/components/layout/PageLayout';
import TestResultsFilters from './TestResultsFilters';
import PassRateTrendSection from './PassRateTrendSection';
import BreakdownInsightsSection from './BreakdownInsightsSection';
import TestRunsInsightsSection from './TestRunsInsightsSection';
import TracesInsightsSection, {
  useTraceEnvironments,
} from './TracesInsightsSection';
import RequirementInsightsView from './RequirementInsightsView';
import SpanInsightsView from './SpanInsightsView';
import {
  SPAN_GROUP,
  SPAN_GROUP_OPTIONS,
  SPAN_SOURCE,
  type SpanGroup,
  type SpanSource,
} from '../utils/span-insights';
import InsightsFailedTestsFab from './InsightsFailedTestsFab';
import InsightsSummarizeFab from './InsightsSummarizeFab';
import { FabGroup } from '@/components/common/Fab';
import {
  DEFAULT_INSIGHTS_FILTERS,
  DEFAULT_INSIGHTS_BREAKDOWN,
  DEFAULT_INSIGHTS_TIME_GRAIN,
  type InsightsBreakdown,
  type InsightsTimeGrain,
  DEFAULT_INSIGHTS_TIME_RANGE,
  normalizeInsightsFilters,
  InsightsFilters,
} from '../types';
import {
  resolveEndpointId,
  chunkRequirementColumns,
  findEndpointIdsWithRuns,
  isRequirementRowExpandable,
} from '../utils/requirement-insights-utils';
import { writeInsightsEndpointId } from '@/utils/insights-endpoint';
import {
  useRequirementInsightsData,
  type RequirementInsightsSeed,
} from '../hooks/useRequirementInsightsData';
import InsightsEmptyState from './InsightsEmptyState';
import { resolveInsightsPageView } from '../utils/insights-page-view';
import { PAGE_HEADERS } from '@/constants/page-headers';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';

/**
 * The page's two views. They share the endpoint, time range and run filters but
 * answer different questions, so they don't share a screen.
 */
const INSIGHTS_TAB_KEYS = ['requirements', 'spans'] as const;
const INSIGHTS_TAB_LABELS: Record<(typeof INSIGHTS_TAB_KEYS)[number], string> =
  {
    requirements: 'By requirement',
    spans: 'By span',
  };
const SPAN_TAB_INDEX = INSIGHTS_TAB_KEYS.indexOf('spans');

interface InsightsPageProps {
  /** Server-resolved endpoint (same pick as `resolveEndpointId`), so the first render already has a selection. */
  initialEndpointId?: string;
  /** Server-fetched insights for the default filters on `initialEndpointId`. */
  initialInsights?: RequirementInsightsSeed['data'];
}

export default function InsightsPage({
  initialEndpointId,
  initialInsights,
}: InsightsPageProps) {
  // As the route's loading view: no fetches, the dashboard drawn loading.
  const skeleton = useSkeletonMode();
  const { activeTab, handleTabChange } = useDetailTabNav(INSIGHTS_TAB_KEYS);
  // The span tab's own toolbar state, kept apart from the requirement search.
  const [spanGroupBy, setSpanGroupBy] = useState<SpanGroup>(
    SPAN_GROUP.SPAN_NAME
  );
  const [spanSearch, setSpanSearch] = useState('');
  // Which results the span tab counts. It lives here, not in the view, so the
  // drawer can offer it beside the page's other filters.
  const [spanSource, setSpanSource] = useState<SpanSource>(SPAN_SOURCE.BOTH);
  const onSpanTab = activeTab === SPAN_TAB_INDEX;
  const { activeProject } = useActiveProject();
  const gate = usePageAuthGate({
    capability: Capability.TestResult.READ,
    resource: 'insights',
    ...PAGE_HEADERS.insights,
  });
  const { progress, markStepComplete } = useOnboarding();
  const queryClient = useQueryClient();
  const userScope = useUserScope();
  const [filters, setFilters] = useState<InsightsFilters>(() =>
    normalizeInsightsFilters({
      ...DEFAULT_INSIGHTS_FILTERS,
      endpointId: initialEndpointId ?? '',
    })
  );
  const [seed] = useState<RequirementInsightsSeed | undefined>(() =>
    initialEndpointId && initialInsights
      ? { filters, data: initialInsights }
      : undefined
  );
  const discovery = useTraceEnvironments(!gate.loading && gate.allowed);
  const [breakdown, setBreakdown] = useState<InsightsBreakdown>(
    DEFAULT_INSIGHTS_BREAKDOWN
  );
  const [timeGrain, setTimeGrain] = useState<InsightsTimeGrain>(
    DEFAULT_INSIGHTS_TIME_GRAIN
  );
  const [searchQuery, setSearchQuery] = useState('');
  const [filterDrawerOpen, setFilterDrawerOpen] = useState(false);
  const [expandedRows, setExpandedRows] = useState<Set<number>>(new Set());
  const {
    data: endpoints = [],
    isLoading: endpointsLoading,
    isError: endpointsHasError,
    refetch: refetchEndpoints,
  } = useEndpoints(
    {
      limit: 100,
      sort_by: 'name',
      sort_order: 'asc',
    },
    !skeleton && !gate.loading && gate.allowed
  );
  const endpointsError = endpointsHasError
    ? 'Failed to load endpoints. Please try again.'
    : null;

  const projectEndpoints = useMemo(
    () =>
      activeProject
        ? endpoints.filter(
            e => String(e.project_id) === String(activeProject.id)
          )
        : endpoints,
    [endpoints, activeProject]
  );

  const {
    summary,
    columns,
    requirementOptions,
    loading: insightsLoading,
    error,
    noRuns,
  } = useRequirementInsightsData(
    filters,
    !skeleton && !gate.loading && gate.allowed,
    seed
  );

  const filteredColumns = useMemo(() => {
    if (breakdown !== 'requirement') return columns;
    const query = searchQuery.trim().toLowerCase();
    if (!query) return columns;
    return columns.filter(column => column.name.toLowerCase().includes(query));
  }, [columns, searchQuery, breakdown]);

  const columnRows = useMemo(
    () => chunkRequirementColumns(filteredColumns),
    [filteredColumns]
  );

  const expandableRowIndices = useMemo(
    () =>
      columnRows.flatMap((row, index) =>
        isRequirementRowExpandable(row) ? [index] : []
      ),
    [columnRows]
  );

  useEffect(() => {
    setExpandedRows(new Set(expandableRowIndices));
  }, [
    filters.endpointId,
    filters.groupBy,
    filters.runFilterMode,
    filters.timeRange,
    filters.testRunIds,
    filters.requirementIds,
    filters.impactIds,
    filters.statusIds,
    expandableRowIndices,
  ]);

  const allExpanded =
    expandableRowIndices.length > 0 &&
    expandableRowIndices.every(index => expandedRows.has(index));

  const handleToggleAll = useCallback(() => {
    setExpandedRows(allExpanded ? new Set() : new Set(expandableRowIndices));
  }, [allExpanded, expandableRowIndices]);

  const handleRowToggle = useCallback((rowIndex: number) => {
    setExpandedRows(prev => {
      const next = new Set(prev);
      if (next.has(rowIndex)) next.delete(rowIndex);
      else next.add(rowIndex);
      return next;
    });
  }, []);

  useEffect(() => {
    if (skeleton || endpointsLoading) return;

    if (projectEndpoints.length === 0) {
      setFilters(prev =>
        prev.endpointId === '' ? prev : { ...prev, endpointId: '' }
      );
      return;
    }

    const projectId = activeProject?.id ? String(activeProject.id) : undefined;
    const hasValidSelection = projectEndpoints.some(
      e => e.id === filters.endpointId
    );
    if (hasValidSelection) return;

    const resolvedId = resolveEndpointId(endpoints, projectId);
    if (!resolvedId) return;

    setFilters(prev =>
      prev.endpointId === resolvedId
        ? prev
        : {
            ...prev,
            endpointId: resolvedId,
            testRunIds: [],
            runFilterMode: 'timeRange',
            timeRange: DEFAULT_INSIGHTS_TIME_RANGE,
          }
    );
  }, [
    skeleton,
    endpointsLoading,
    endpoints,
    activeProject?.id,
    projectEndpoints,
    filters.endpointId,
  ]);

  const handleFiltersChange = useCallback((newFilters: InsightsFilters) => {
    setFilters(normalizeInsightsFilters(newFilters));
  }, []);

  const selectedEndpointName = useMemo(
    () => projectEndpoints.find(e => e.id === filters.endpointId)?.name,
    [projectEndpoints, filters.endpointId]
  );

  const visibleRequirementNames = useMemo(
    () => filteredColumns.map(column => column.name),
    [filteredColumns]
  );

  const fabLoading = endpointsLoading || insightsLoading;

  const resolvedPageView = resolveInsightsPageView({
    endpointsLoading,
    endpointsError,
    projectEndpointCount: projectEndpoints.length,
    endpointId: filters.endpointId,
    insightsLoading,
    error,
    noRuns,
  });
  const pageView = skeleton ? 'content' : resolvedPageView;

  // Insights show one endpoint at a time, so an empty one shouldn't hide that
  // a sibling endpoint has results.
  const otherEndpoints = useMemo(
    () => projectEndpoints.filter(e => e.id !== filters.endpointId),
    [projectEndpoints, filters.endpointId]
  );
  const { data: endpointIdsWithRuns = [] } = useQuery({
    queryKey: [
      'insights-endpoints-with-runs',
      otherEndpoints.map(e => e.id),
      filters.timeRange,
    ],
    queryFn: () =>
      findEndpointIdsWithRuns(
        otherEndpoints.map(e => e.id),
        filters.timeRange
      ),
    enabled: pageView === 'empty-no-test-results' && otherEndpoints.length > 0,
  });
  const endpointsWithResults = useMemo(
    () =>
      otherEndpoints
        .filter(e => endpointIdsWithRuns.includes(e.id))
        .map(e => ({ id: e.id, name: e.name })),
    [otherEndpoints, endpointIdsWithRuns]
  );

  const handleSelectEndpoint = useCallback((endpointId: string) => {
    writeInsightsEndpointId(endpointId);
    setFilters(prev =>
      normalizeInsightsFilters({ ...prev, endpointId, testRunIds: [] })
    );
  }, []);

  // Counts as reviewed only once real results are on screen, not an empty state
  const showsResults =
    !skeleton &&
    pageView === 'content' &&
    !!filters.endpointId &&
    !insightsLoading &&
    !error &&
    !noRuns;
  // Needs step 2 first: the seeded example endpoint has results of its own
  useEffect(() => {
    if (!showsResults || progress.insightsReviewed) return;
    if (progress.agentTested) {
      markStepComplete('insightsReviewed');
    } else {
      // The status is only re-read on mount and focus, so a run started
      // since then wouldn't count yet
      queryClient.invalidateQueries({
        queryKey: onboardingStatusKeys.all(userScope),
      });
    }
  }, [
    showsResults,
    progress.agentTested,
    progress.insightsReviewed,
    markStepComplete,
    queryClient,
    userScope,
  ]);

  const filterBarProps = {
    filters,
    onFiltersChange: handleFiltersChange,
    environmentOptions: discovery.environmentOptions,
    breakdown,
    projectEndpoints,
    endpointsLoading,
    requirementOptions,
    searchQuery,
    onSearchChange: setSearchQuery,
    filterDrawerOpen,
    onFilterDrawerOpenChange: setFilterDrawerOpen,
  } as const;

  if (!gate.ready) return gate.node;

  return (
    <PageLayout
      title={PAGE_HEADERS.insights.title}
      description={PAGE_HEADERS.insights.description}
      breadcrumbs={[]}
      actions={
        // Both summarise requirements and list failed *tests*, so neither
        // answers anything the by-span view is showing.
        onSpanTab ? undefined : (
          <FabGroup>
            <InsightsSummarizeFab
              filters={filters}
              endpointName={selectedEndpointName}
              visibleRequirementNames={visibleRequirementNames}
              loading={fabLoading}
              disabled={projectEndpoints.length === 0}
            />
            <InsightsFailedTestsFab
              filters={filters}
              failedCount={summary?.failed ?? 0}
              loading={fabLoading}
              disabled={projectEndpoints.length === 0}
            />
          </FabGroup>
        )
      }
    >
      <Box
        sx={{
          display: 'flex',
          flexDirection: 'column',
          gap: 0,
        }}
      >
        {pageView === 'loading-endpoints' ? (
          <Box sx={{ display: 'flex', justifyContent: 'center', py: 10 }}>
            <CircularProgress aria-label="Loading endpoints" />
          </Box>
        ) : pageView === 'endpoints-error' ? (
          <Box sx={{ mt: 2 }}>
            <Alert
              severity="error"
              action={
                <Button
                  color="inherit"
                  size="small"
                  onClick={() => refetchEndpoints()}
                >
                  Retry
                </Button>
              }
            >
              {endpointsError}
            </Alert>
          </Box>
        ) : pageView === 'empty-no-endpoints' ? (
          <InsightsEmptyState variant="no-endpoints" />
        ) : pageView === 'empty-no-test-results' ? (
          <>
            <TestResultsFilters {...filterBarProps} variant="compact" />
            <InsightsEmptyState
              variant="no-test-results"
              endpointName={selectedEndpointName}
              endpointsWithResults={endpointsWithResults}
              hasOtherEndpoints={otherEndpoints.length > 0}
              onSelectEndpoint={handleSelectEndpoint}
              onSwitchEndpoint={() => setFilterDrawerOpen(true)}
            />
            <TracesInsightsSection
              filters={filters}
              discovery={discovery}
              onEnvironmentsChange={environments =>
                setFilters(prev => ({ ...prev, environments }))
              }
            />
          </>
        ) : (
          <>
            <DetailTabNav
              tabs={INSIGHTS_TAB_KEYS.map(key => ({
                key,
                label: INSIGHTS_TAB_LABELS[key],
              }))}
              activeIndex={activeTab}
              onChange={handleTabChange}
              aria-label="Insights views"
              sx={{ mb: 1 }}
            />

            <TestResultsFilters
              {...filterBarProps}
              {...(onSpanTab
                ? {
                    searchQuery: spanSearch,
                    onSearchChange: setSpanSearch,
                    searchPlaceholder: 'Search spans…',
                    pillTabs: SPAN_GROUP_OPTIONS,
                    pillValue: spanGroupBy,
                    onPillChange: (value: string) =>
                      setSpanGroupBy(value as SpanGroup),
                    pillGroupLabel: 'Break down by',
                    filterScope: 'spans' as const,
                    spanSource,
                    onSpanSourceChange: setSpanSource,
                  }
                : {})}
              showExpandToggle={
                !onSpanTab &&
                !fabLoading &&
                expandableRowIndices.length > 0 &&
                projectEndpoints.length > 0
              }
              allExpanded={allExpanded}
              onToggleAll={handleToggleAll}
            />

            {!onSpanTab && (
              <>
                <Typography component="h2" variant="h6" mt={3}>
                  Pass rate over time
                </Typography>
                <PassRateTrendSection
                  filters={filters}
                  timeGrain={timeGrain}
                  onTimeGrainChange={setTimeGrain}
                />
                <Typography component="h2" variant="h6" mt={3}>
                  Results breakdown
                </Typography>
                <BreakdownInsightsSection
                  filters={filters}
                  breakdown={breakdown}
                  onBreakdownChange={value => {
                    setSearchQuery('');
                    setBreakdown(value);
                  }}
                  searchQuery={searchQuery}
                  endpointName={selectedEndpointName}
                >
                  <RequirementInsightsView
                    filters={filters}
                    insights={{
                      summary,
                      columns: filteredColumns,
                      loading: skeleton || insightsLoading,
                      error,
                      noRuns,
                    }}
                    searchQuery={searchQuery}
                    endpointName={selectedEndpointName}
                    endpointsLoading={endpointsLoading}
                    columnRows={columnRows}
                    expandedRows={expandedRows}
                    onRowToggle={handleRowToggle}
                  />
                </BreakdownInsightsSection>
                <Typography component="h2" variant="h6" mt={3}>
                  Test runs
                </Typography>
                <TestRunsInsightsSection filters={filters} />
                <TracesInsightsSection
                  filters={filters}
                  discovery={discovery}
                  onEnvironmentsChange={environments =>
                    setFilters(prev => ({ ...prev, environments }))
                  }
                />
              </>
            )}

            {onSpanTab && (
              <SpanInsightsView
                filters={filters}
                enabled={!skeleton && gate.allowed && !!filters.endpointId}
                groupBy={spanGroupBy}
                source={spanSource}
                endpointName={selectedEndpointName}
                searchQuery={spanSearch}
              />
            )}
          </>
        )}
      </Box>
    </PageLayout>
  );
}
