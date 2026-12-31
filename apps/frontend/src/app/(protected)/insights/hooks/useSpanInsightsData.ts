import { useQuery } from '@tanstack/react-query';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { PassFailStats } from '@/utils/api-client/interfaces/test-results';
import { insightsSpanKeys } from '@/constants/query-keys';
import type { InsightsFilters } from '../types';
import {
  buildSpanInsightsQueries,
  spanGroupItems,
  spanSummaryStats,
  type SpanGroup,
  type SpanGroupItem,
  type SpanSource,
} from '../utils/span-insights';

export interface SpanInsightsData {
  summary: PassFailStats | null;
  items: SpanGroupItem[];
  loading: boolean;
  error: Error | null;
}

// One array for every render without data, so memos on it hold.
const NO_ITEMS: SpanGroupItem[] = [];

/** The `metric_unit` verdicts in scope: their totals, and each group with its metrics. */
export function useSpanInsightsData({
  filters,
  source,
  groupBy,
  enabled,
}: {
  filters: InsightsFilters;
  source: SpanSource;
  groupBy: SpanGroup;
  enabled: boolean;
}): SpanInsightsData {
  const { data, isLoading, error } = useQuery({
    queryKey: insightsSpanKeys.scope({
      endpointId: filters.endpointId,
      timeRange: filters.timeRange,
      testRunIds: filters.testRunIds,
      includeDevRuns: filters.includeDevRuns,
      source,
      groupBy,
    }),
    queryFn: async () => {
      const response = await new ApiClientFactory()
        .getInsightsClient()
        .getInsightsQuery(
          buildSpanInsightsQueries({ filters, source, groupBy })
        );
      return {
        summary: spanSummaryStats(response.summary?.rows ?? []),
        items: spanGroupItems(
          response.breakdown?.rows ?? [],
          response.metrics?.rows ?? [],
          groupBy
        ),
      };
    },
    enabled,
  });
  return {
    summary: data?.summary ?? null,
    items: data?.items ?? NO_ITEMS,
    loading: isLoading,
    error,
  };
}
