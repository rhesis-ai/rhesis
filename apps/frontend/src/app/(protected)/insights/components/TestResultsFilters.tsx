'use client';

import React, { useMemo, useState } from 'react';
import { Box, Button } from '@mui/material';
import GridToolbar, {
  directoryToolbarProps,
  ToolbarPillTabs,
  type ToolbarPillTab,
} from '@/components/common/GridToolbar';
import { Endpoint } from '@/utils/api-client/interfaces/endpoint';
import { writeInsightsEndpointId } from '@/utils/insights-endpoint';
import {
  DEFAULT_INSIGHTS_FILTERS,
  type InsightsBreakdown,
  INSIGHTS_GROUP_BY_OPTIONS,
  InsightsFilters,
  InsightsGroupBy,
} from '../types';
import type { SpanSource } from '../utils/span-insights';
import InsightsFilterDrawer, {
  countActiveInsightsDrawerFilters,
  hasActiveInsightsDrawerFilters,
  type InsightsDrawerFilters,
  type InsightsFilterScope,
} from './InsightsFilterDrawer';
import { InsightsRequirementOption } from '../utils/insights-filter-utils';
import {
  SkeletonSlot,
  useSkeletonMode,
} from '@/components/loading/SkeletonMode';

interface TestResultsFiltersProps {
  filters: InsightsFilters;
  breakdown?: InsightsBreakdown;
  environmentOptions?: string[];
  onFiltersChange: (filters: InsightsFilters) => void;
  projectEndpoints: Endpoint[];
  endpointsLoading: boolean;
  requirementOptions: InsightsRequirementOption[];
  searchQuery: string;
  onSearchChange: (value: string) => void;
  showExpandToggle?: boolean;
  allExpanded?: boolean;
  onToggleAll?: () => void;
  /**
   * `compact` keeps endpoint/test-run controls (filter drawer) but hides
   * requirement search — used on the no-test-results empty state.
   */
  variant?: 'full' | 'compact';
  /**
   * Replaces the Requirement / Impact / Parent pills, for a tab that groups by
   * something else. All four go together, with `searchPlaceholder`.
   */
  pillTabs?: ToolbarPillTab[];
  pillValue?: string;
  onPillChange?: (value: string) => void;
  pillGroupLabel?: string;
  searchPlaceholder?: string;
  /** Which drawer sections the view behind this bar actually filters by. */
  filterScope?: InsightsFilterScope;
  /** The by-span view's source, offered in the drawer when the scope is 'spans'. */
  spanSource?: SpanSource;
  onSpanSourceChange?: (source: SpanSource) => void;
  /** Controls the filter drawer from outside; uncontrolled when omitted. */
  filterDrawerOpen?: boolean;
  onFilterDrawerOpenChange?: (open: boolean) => void;
}

export default function TestResultsFilters({
  filters,
  breakdown = 'requirement',
  environmentOptions,
  onFiltersChange,
  projectEndpoints,
  endpointsLoading,
  requirementOptions,
  searchQuery,
  onSearchChange,
  showExpandToggle = false,
  allExpanded = false,
  onToggleAll,
  variant = 'full',
  pillTabs,
  pillValue,
  onPillChange,
  pillGroupLabel = 'Group by',
  searchPlaceholder,
  filterScope = 'requirements',
  spanSource,
  onSpanSourceChange,
  filterDrawerOpen: controlledDrawerOpen,
  onFilterDrawerOpenChange,
}: TestResultsFiltersProps) {
  const placeholders: Record<InsightsBreakdown, string> = {
    requirement: 'Search requirements…',
    topic: 'Search topics…',
    category: 'Search categories…',
    test_set: 'Search test sets…',
    endpoint: 'Search endpoints…',
  };
  const requirements = breakdown === 'requirement';
  const skeleton = useSkeletonMode();
  const isCompact = variant === 'compact';
  const [uncontrolledDrawerOpen, setUncontrolledDrawerOpen] = useState(false);
  const filterDrawerOpen = controlledDrawerOpen ?? uncontrolledDrawerOpen;
  const setFilterDrawerOpen = (open: boolean) => {
    setUncontrolledDrawerOpen(open);
    onFilterDrawerOpenChange?.(open);
  };

  const drawerFilters = useMemo<InsightsDrawerFilters>(
    () => ({
      endpointId: filters.endpointId,
      requirementIds: filters.requirementIds,
      impactIds: filters.impactIds,
      statusIds: filters.statusIds,
      timeRange: filters.timeRange,
      testRunIds: filters.testRunIds,
      environments: filters.environments,
      testSetIds: filters.testSetIds,
      includeExperiments: filters.includeExperiments,
      runTags: filters.runTags,
    }),
    [
      filters.endpointId,
      filters.requirementIds,
      filters.impactIds,
      filters.statusIds,
      filters.timeRange,
      filters.testRunIds,
      filters.environments,
      filters.testSetIds,
      filters.includeExperiments,
      filters.runTags,
    ]
  );

  const handleDrawerApply = (next: InsightsDrawerFilters) => {
    if (next.endpointId) {
      writeInsightsEndpointId(next.endpointId);
    }
    onFiltersChange({
      ...filters,
      ...next,
    });
  };

  const hasActiveFilters = hasActiveInsightsDrawerFilters(
    drawerFilters,
    filterScope
  );

  // Group-by is a view choice, not a filter, so a reset leaves it alone.
  const handleResetAllFilters = () => {
    onFiltersChange({ ...DEFAULT_INSIGHTS_FILTERS, groupBy: filters.groupBy });
  };

  const handleGroupByChange = (value: string) => {
    onFiltersChange({ ...filters, groupBy: value as InsightsGroupBy });
  };

  return (
    <>
      <GridToolbar
        searchQuery={searchQuery}
        onSearchChange={onSearchChange}
        searchPlaceholder={searchPlaceholder ?? placeholders[breakdown]}
        showSearch={!isCompact}
        onFilterClick={() => setFilterDrawerOpen(true)}
        hasActiveFilters={hasActiveFilters}
        activeFilterCount={countActiveInsightsDrawerFilters(
          drawerFilters,
          filterScope
        )}
        {...directoryToolbarProps}
        middleContent={
          <Box
            sx={{
              flex: 1,
              display: 'flex',
              alignItems: 'center',
              gap: 1,
              flexWrap: 'wrap',
            }}
          >
            {(requirements || pillTabs) && (
              <Box role="group" aria-label={pillGroupLabel}>
                <ToolbarPillTabs
                  tabs={pillTabs ?? INSIGHTS_GROUP_BY_OPTIONS}
                  activeValue={pillValue ?? filters.groupBy}
                  onChange={onPillChange ?? handleGroupByChange}
                />
              </Box>
            )}
            {requirements && !isCompact && showExpandToggle && onToggleAll ? (
              <Button size="small" variant="text" onClick={onToggleAll}>
                {allExpanded ? 'Collapse all' : 'Expand all'}
              </Button>
            ) : null}
            {/* The loaded page always has an endpoint selected, which counts as a filter. */}
            {hasActiveFilters || skeleton ? (
              <SkeletonSlot>
                <Button
                  size="small"
                  variant="text"
                  onClick={handleResetAllFilters}
                >
                  Reset filters
                </Button>
              </SkeletonSlot>
            ) : null}
          </Box>
        }
      />

      {!skeleton && (
        <InsightsFilterDrawer
          open={filterDrawerOpen}
          onClose={() => setFilterDrawerOpen(false)}
          filters={drawerFilters}
          environmentOptions={environmentOptions}
          projectEndpoints={projectEndpoints}
          endpointsLoading={endpointsLoading}
          requirementOptions={requirementOptions}
          onApply={handleDrawerApply}
          scope={filterScope}
          spanSource={spanSource}
          onSpanSourceChange={onSpanSourceChange}
        />
      )}
    </>
  );
}
