'use client';

import React from 'react';
import { Alert, Box, CircularProgress, Typography } from '@mui/material';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import ArchitectChart, {
  ArchitectChartBoundary,
} from '@/app/(protected)/architect/components/ArchitectChart';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';
import { fetchInsightsQueryTestRunIds } from '@/hooks/useInsightsFailedTestIds';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type { InsightsQuery } from '@/utils/api-client/interfaces/insights';
import type { ArchitectChartSpec } from '@/utils/architect/charts';
import type { InsightsFilters } from '../types';

export async function fetchChartRows(name: string, query: InsightsQuery) {
  const response = await new ApiClientFactory()
    .getInsightsClient()
    .getInsightsQuery({ [name]: query });
  return response[name].rows;
}

export function useResultRows(
  name: string,
  queryKey: readonly unknown[],
  filters: InsightsFilters,
  build: (ids: string[]) => InsightsQuery,
  compareEndpoints = false
) {
  const authenticated = useIsAuthenticated();
  const skeleton = useSkeletonMode();
  const client = useQueryClient();
  return useQuery({
    queryKey,
    enabled: authenticated && !skeleton && !!filters.endpointId,
    queryFn: async () => {
      // The API treats an empty filter list as unrestricted.
      const selections = [
        filters.requirementIds,
        filters.statusIds,
        filters.impactIds,
      ];
      if (selections.some(ids => ids?.length === 0)) return [];
      if (compareEndpoints) return fetchChartRows(name, build([]));
      const ids = await fetchInsightsQueryTestRunIds(client, filters);
      return ids.length ? fetchChartRows(name, build(ids)) : [];
    },
  });
}

export default function InsightsCharts({
  specs,
  query,
  empty = 'No results match these filters.',
}: {
  specs: ArchitectChartSpec[];
  query: { isLoading: boolean; isError: boolean };
  empty?: string;
}) {
  const skeleton = useSkeletonMode();
  if (!specs.length) return null;
  if (skeleton || query.isLoading) {
    return <CircularProgress aria-label={`Loading ${specs[0].title}`} />;
  }
  if (query.isError) {
    return <Alert severity="error">Could not load {specs[0].title}.</Alert>;
  }
  if (!specs[0].rows.length) {
    return <Typography color="text.secondary">{empty}</Typography>;
  }
  return (
    <Box
      sx={{
        display: 'grid',
        gap: 2,
        gridTemplateColumns: {
          xs: 'minmax(0, 1fr)',
          lg: `repeat(${specs.length}, minmax(0, 1fr))`,
        },
      }}
    >
      {specs.map(spec => (
        <ArchitectChartBoundary key={spec.title} title={spec.title}>
          <ArchitectChart spec={spec} />
        </ArchitectChartBoundary>
      ))}
    </Box>
  );
}
