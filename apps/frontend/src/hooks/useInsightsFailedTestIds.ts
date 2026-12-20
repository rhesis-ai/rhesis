'use client';

import { useMemo } from 'react';
import {
  useQuery,
  useQueryClient,
  type QueryClient,
} from '@tanstack/react-query';
import {
  insightsFailedTestIdsKeys,
  insightsTestRunIdsKeys,
} from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { resolveInsightsTimeRange } from '@/app/(protected)/insights/types';
import { resolveInsightsQueryTestRunIds } from '@/app/(protected)/insights/utils/requirement-insights-utils';
import {
  fetchFailedTestIdsForInsights,
  type InsightsFailedTestsScope,
  type InsightsRunContextFilters,
  type InsightsTestOutcome,
} from '@/app/(protected)/insights/utils/insights-failed-tests';

export type InsightsFailedTestIdsFilters = InsightsRunContextFilters &
  InsightsFailedTestsScope;

export function toInsightsFailedTestIdsScope(
  filters: InsightsFailedTestIdsFilters
) {
  return {
    endpointId: filters.endpointId,
    runFilterMode: filters.runFilterMode,
    timeRange: resolveInsightsTimeRange(filters.timeRange),
    testRunIds: [...filters.testRunIds].sort(),
    testSetIds: [...(filters.testSetIds ?? [])].sort(),
    includeExperiments: filters.includeExperiments,
    runTags: [...filters.runTags].sort(),
    ...(filters.requirementId ? { requirementId: filters.requirementId } : {}),
    ...(filters.impactId ? { impactId: filters.impactId } : {}),
    ...(filters.requirementParentId
      ? { requirementParentId: filters.requirementParentId }
      : {}),
    ...(filters.metricName ? { metricName: filters.metricName } : {}),
    ...(filters.topicName ? { topicName: filters.topicName } : {}),
    outcome: filters.outcome === 'all' ? 'all' : 'failed',
  };
}

export function toInsightsTestRunIdsScope(filters: InsightsRunContextFilters) {
  return {
    endpointId: filters.endpointId,
    runFilterMode: filters.runFilterMode,
    timeRange: resolveInsightsTimeRange(filters.timeRange),
    testRunIds: [...filters.testRunIds].sort(),
    testSetIds: [...(filters.testSetIds ?? [])].sort(),
    includeExperiments: filters.includeExperiments,
    runTags: [...filters.runTags].sort(),
  };
}

export async function fetchInsightsQueryTestRunIds(
  queryClient: QueryClient,
  filters: InsightsRunContextFilters
): Promise<string[]> {
  const normalized: InsightsRunContextFilters = {
    endpointId: filters.endpointId,
    runFilterMode: filters.runFilterMode,
    timeRange: resolveInsightsTimeRange(filters.timeRange),
    testRunIds: filters.testRunIds,
    testSetIds: [...(filters.testSetIds ?? [])].sort(),
    includeExperiments: filters.includeExperiments,
    runTags: filters.runTags,
  };

  return queryClient.fetchQuery({
    queryKey: insightsTestRunIdsKeys.scope(
      toInsightsTestRunIdsScope(normalized)
    ),
    queryFn: () => resolveInsightsQueryTestRunIds(normalized),
  });
}

async function insightsFailedTestIdsQueryFn(
  queryClient: QueryClient,
  filters: InsightsFailedTestIdsFilters
): Promise<string[]> {
  const testRunIds = await fetchInsightsQueryTestRunIds(queryClient, filters);
  return fetchFailedTestIdsForInsights({
    ...filters,
    timeRange: resolveInsightsTimeRange(filters.timeRange),
    testRunIds,
  });
}

export async function fetchInsightsFailedTestIds(
  queryClient: QueryClient,
  filters: InsightsFailedTestIdsFilters
): Promise<string[]> {
  return queryClient.fetchQuery({
    queryKey: insightsFailedTestIdsKeys.scope(
      toInsightsFailedTestIdsScope(filters)
    ),
    queryFn: () => insightsFailedTestIdsQueryFn(queryClient, filters),
  });
}

export function prefetchInsightsFailedTestIds(
  queryClient: QueryClient,
  filters: InsightsFailedTestIdsFilters
): Promise<void> {
  return queryClient.prefetchQuery({
    queryKey: insightsFailedTestIdsKeys.scope(
      toInsightsFailedTestIdsScope(filters)
    ),
    queryFn: () => insightsFailedTestIdsQueryFn(queryClient, filters),
  });
}

export function useInsightsFailedTestIds(
  filters: InsightsFailedTestIdsFilters | null | undefined,
  enabled = true
) {
  const queryClient = useQueryClient();
  const isAuthenticated = useIsAuthenticated();

  // Extracted so the dependency array holds a plain value the lint rule can
  // check statically; the join keeps testRunIds compared by value, not identity.
  const testRunIdsKey = filters?.testRunIds?.join(',');
  const testSetIdsKey = filters?.testSetIds?.join(',');
  const runTagsKey = filters?.runTags?.join('\u0000');

  const scope = useMemo(
    () => (filters ? toInsightsFailedTestIdsScope(filters) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- field-level deps; testRunIds by value
    [
      filters?.endpointId,
      filters?.runFilterMode,
      filters?.timeRange,
      testRunIdsKey,
      testSetIdsKey,
      filters?.includeExperiments,
      runTagsKey,
      filters?.requirementId,
      filters?.impactId,
      filters?.requirementParentId,
      filters?.metricName,
      filters?.topicName,
      filters?.outcome,
    ]
  );

  return useQuery({
    queryKey: scope
      ? insightsFailedTestIdsKeys.scope(scope)
      : insightsFailedTestIdsKeys.all(),
    queryFn: () => {
      // `enabled` below gates on filters?.endpointId, so this cannot run with
      // null filters. The explicit guard is what lets TypeScript drop the
      // non-null assertion that used to sit here.
      if (!filters) {
        throw new Error(
          'useInsightsFailedTestIds: queryFn ran without filters'
        );
      }
      return insightsFailedTestIdsQueryFn(queryClient, filters);
    },
    enabled: enabled && isAuthenticated && !!filters?.endpointId && !!scope,
  });
}

export function insightsOverallFailedScope(
  filters: InsightsRunContextFilters,
  outcome: InsightsTestOutcome = 'failed'
): InsightsFailedTestIdsFilters {
  return {
    endpointId: filters.endpointId,
    runFilterMode: filters.runFilterMode,
    timeRange: resolveInsightsTimeRange(filters.timeRange),
    testRunIds: filters.testRunIds,
    ...(filters.testSetIds ? { testSetIds: filters.testSetIds } : {}),
    includeExperiments: filters.includeExperiments,
    runTags: filters.runTags,
    outcome,
  };
}
