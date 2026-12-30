import { useQuery } from '@tanstack/react-query';
import { insightsTestCountKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import {
  insightsTestsQuery,
  type InsightsFailedTestsFilter,
} from '@/app/(protected)/insights/utils/insights-failed-tests';
import { ApiClientFactory } from '@/utils/api-client/client-factory';

/** How many tests an Insights drill-down opens, whatever the grid filters on top. */
export function useInsightsTestCount(filter: InsightsFailedTestsFilter | null) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery({
    queryKey: insightsTestCountKeys.scope(filter),
    queryFn: async () => {
      if (!filter) return 0;
      const page = await new ApiClientFactory()
        .getTestsClient()
        .getTests({ skip: 0, limit: 1, insights: insightsTestsQuery(filter) });
      return page.pagination.totalCount;
    },
    enabled: isAuthenticated && !!filter,
  });
}
