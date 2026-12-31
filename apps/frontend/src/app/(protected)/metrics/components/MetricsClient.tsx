'use client';

import * as React from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useNotifications } from '@/components/common/NotificationContext';
import ErrorBoundary from '@/components/common/ErrorBoundary';
import type {
  MetricDetail,
  MetricTargetChoice,
} from '@/utils/api-client/interfaces/metric';
import type { RequirementOption } from '@/utils/api-client/interfaces/requirement';
import type { TypeLookup } from '@/utils/api-client/interfaces/type-lookup';
import type { UUID } from 'crypto';
import { useList } from '@/hooks/useList';
import { useSavedTargets } from '@/hooks/useSavedTargets';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';
import {
  useTypeLookups,
  useRequirements,
  useMetricTargets,
} from '@/hooks/useLookups';
import { METRIC_SORTS, metricsList, type MetricSort } from './list';
import {
  filtersFromSearchParams,
  sortFromSearchParams,
  withMetricUrlState,
} from './metric-url-state';

import MetricsDirectoryTab, {
  type FilterState,
  type FilterOptions,
} from './MetricsDirectoryTab';
import { LIST_PAGE_PARAM } from '@/hooks/usePaginatedList';

/** Filter options that are fixed rather than resolved from the backend. */
const STATIC_FILTER_OPTIONS = {
  scoreType: [
    { value: 'numeric', label: 'Numeric' },
    { value: 'categorical', label: 'Categorical' },
  ],
} satisfies Pick<FilterOptions, 'scoreType'>;

// Stable identities: an inline `data = []` default would mint a fresh array
// each render while a query is pending, so the memo below would never hold.
const NO_TYPE_LOOKUPS: TypeLookup[] = [];
const NO_REQUIREMENTS: RequirementOption[] = [];
const NO_TARGETS: MetricTargetChoice[] = [];

/** Drops duplicate `type_value` rows so repeated options can't collide as React keys. */
function uniqueByTypeValue(types: TypeLookup[]): TypeLookup[] {
  return Array.from(new Map(types.map(t => [t.type_value, t])).values());
}

interface MetricsClientProps {
  organizationId: UUID;
  /** Server-fetched first page — when present, skips the initial client fetch. */
  initialData?: MetricDetail[];
  initialTotalCount?: number;
}

export default function MetricsClientComponent({
  organizationId,
  initialData,
  initialTotalCount = 0,
}: MetricsClientProps) {
  const searchParams = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const notifications = useNotifications();
  // As the route's loading view: no list fetch and no URL writes.
  const skeleton = useSkeletonMode();

  const assignMode = searchParams.get('assignMode') === 'true';

  // Read once from the URL; this state owns the filters after mount and writes them back.
  const [filters, setFilters] = React.useState<FilterState>(() =>
    filtersFromSearchParams(new URLSearchParams(searchParams.toString()))
  );

  const [sort, setSort] = React.useState<MetricSort>(() =>
    sortFromSearchParams(new URLSearchParams(searchParams.toString()))
  );

  React.useEffect(() => {
    if (skeleton) return;
    const current = new URLSearchParams(window.location.search);
    const next = withMetricUrlState(current, filters, sort);
    if (next.toString() === current.toString()) return;
    const query = next.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, {
      scroll: false,
    });
  }, [filters, pathname, router, skeleton, sort]);

  const {
    data: metrics,
    setData: setMetrics,
    totalCount,
    isLoading,
    error,
    page,
    rowsPerPage,
    onPageChange: handlePageChange,
    onRowsPerPageChange: handleRowsPerPageChange,
    refresh: handleRefresh,
    ready,
    gateNode,
    fromCache,
  } = useList(metricsList, {
    filters,
    sort: METRIC_SORTS[sort],
    enabled: !skeleton,
    initialData,
    initialTotalCount,
    pageParam: LIST_PAGE_PARAM,
    onError: () => {
      notifications.show('Failed to load metrics data', {
        severity: 'error',
        autoHideDuration: 4000,
      });
    },
  });

  // Options come from the reference tables, not the metrics on screen: that
  // list is server-paginated and server-filtered, so deriving from it hides
  // values on later pages and drops the rest as soon as a filter is applied.
  const { data: backendTypes = NO_TYPE_LOOKUPS } = useTypeLookups(
    "type_name eq 'BackendType'",
    ready
  );
  const { data: metricTypes = NO_TYPE_LOOKUPS } = useTypeLookups(
    "type_name eq 'MetricType'",
    ready
  );
  const { data: allRequirements = NO_REQUIREMENTS } = useRequirements(ready);
  const { data: targets = NO_TARGETS } = useMetricTargets(ready);
  const { data: savedTargets } = useSavedTargets(ready);

  const filterOptions = React.useMemo<FilterOptions>(
    () => ({
      ...STATIC_FILTER_OPTIONS,
      backend: uniqueByTypeValue(backendTypes).map(t => ({
        type_value:
          t.type_value.charAt(0).toUpperCase() + t.type_value.slice(1),
      })),
      type: uniqueByTypeValue(metricTypes).map(t => ({
        type_value: t.type_value,
        description: t.description || '',
      })),
      requirement: allRequirements
        .filter(b => b.name?.trim())
        .map(b => ({ id: b.id, name: b.name })),
      target: targets.map(t => ({ value: t.on, label: t.label })),
      savedTarget: savedTargets,
    }),
    [backendTypes, metricTypes, allRequirements, targets, savedTargets]
  );

  if (!ready) return gateNode;

  return (
    <ErrorBoundary>
      <MetricsDirectoryTab
        organizationId={organizationId}
        metrics={metrics}
        totalCount={totalCount}
        page={page}
        rowsPerPage={rowsPerPage}
        onPageChange={handlePageChange}
        onRowsPerPageChange={handleRowsPerPageChange}
        onRefresh={handleRefresh}
        filters={filters}
        filterOptions={filterOptions}
        targetChoices={targets}
        isLoading={isLoading}
        error={error}
        setFilters={setFilters}
        sort={sort}
        onSortChange={setSort}
        setMetrics={setMetrics}
        assignMode={assignMode}
        fromCache={fromCache}
      />
    </ErrorBoundary>
  );
}
