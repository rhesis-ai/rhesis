'use client';

import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';
import { insightsTestRunKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import type { InsightsFilters } from '../types';
import {
  buildTestRunsQuery,
  buildTestRunsSpecs,
} from '../utils/insights-charts';
import InsightsCharts, { fetchChartRows } from './InsightsCharts';

export default function TestRunsInsightsSection({
  filters,
}: {
  filters: InsightsFilters;
}) {
  const authenticated = useIsAuthenticated();
  const skeleton = useSkeletonMode();
  const { endpointId, timeRange, testRunIds, testSetIds } = filters;
  const query = useQuery({
    queryKey: insightsTestRunKeys.scope({
      endpointId,
      timeRange,
      testRunIds,
      testSetIds,
    }),
    enabled: authenticated && !skeleton && !!endpointId,
    queryFn: () => fetchChartRows('testRuns', buildTestRunsQuery(filters)),
  });
  return (
    <InsightsCharts
      query={query}
      specs={buildTestRunsSpecs(query.data ?? [])}
    />
  );
}
