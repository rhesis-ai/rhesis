'use client';

import { useQuery } from '@tanstack/react-query';
import type { UUID } from 'crypto';
import { metricKeys } from '@/constants/query-keys';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';

/** One metric, fetched only while `enabled`. */
export function useMetricDetail(metricId: string, enabled = true) {
  const isAuthenticated = useIsAuthenticated();
  return useQuery<MetricDetail>({
    queryKey: metricKeys.detail(metricId),
    queryFn: () =>
      new ApiClientFactory().getMetricsClient().getMetric(metricId as UUID),
    enabled: enabled && Boolean(metricId) && isAuthenticated,
  });
}
