'use client';

import React from 'react';
import { Autocomplete, Box, TextField, Typography } from '@mui/material';
import { useQuery } from '@tanstack/react-query';
import { useSkeletonMode } from '@/components/loading/SkeletonMode';
import { insightsTraceKeys } from '@/constants/query-keys';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { useIsAuthenticated } from '@/hooks/useIsAuthenticated';
import type { InsightsFilters } from '../types';
import {
  buildTraceEnvironmentsQuery,
  buildTracesByDayQuery,
  buildTracesByDaySpecs,
  extractTraceEnvironments,
} from '../utils/insights-charts';
import InsightsCharts, { fetchChartRows } from './InsightsCharts';

export function useTraceEnvironments(enabled: boolean) {
  const { activeProject } = useActiveProject();
  const authenticated = useIsAuthenticated();
  const skeleton = useSkeletonMode();
  const projectId = activeProject?.id;
  const discovery = useQuery({
    queryKey: insightsTraceKeys.environments(projectId),
    enabled: enabled && authenticated && !skeleton && !!projectId,
    queryFn: () =>
      fetchChartRows('traceEnvironments', buildTraceEnvironmentsQuery()),
    select: extractTraceEnvironments,
  });
  return { projectId, ...discovery.data };
}

export default function TracesInsightsSection({
  filters,
  discovery,
  onEnvironmentsChange,
}: {
  filters: InsightsFilters;
  onEnvironmentsChange: (values: string[]) => void;
  discovery: ReturnType<typeof useTraceEnvironments>;
}) {
  const authenticated = useIsAuthenticated();
  const skeleton = useSkeletonMode();
  const { projectId, hasProjectTraces } = discovery;
  const { timeRange, environments } = filters;
  const visible =
    authenticated && !skeleton && !!projectId && !!hasProjectTraces;
  const query = useQuery({
    queryKey: insightsTraceKeys.byDay(projectId, timeRange, environments),
    enabled: visible,
    queryFn: () =>
      fetchChartRows('tracesByDay', buildTracesByDayQuery(filters)),
  });
  if (!visible) return null;
  return (
    <Box component="section">
      <Typography component="h2" variant="h6" mt={3} gutterBottom>
        Traces
      </Typography>
      {!!discovery.environmentOptions?.length && (
        <Autocomplete
          multiple
          size="small"
          sx={{ maxWidth: 360, mb: 2 }}
          options={discovery.environmentOptions}
          value={environments}
          onChange={(_, next) => onEnvironmentsChange(next)}
          renderInput={params => (
            <TextField {...params} label="Trace environments" />
          )}
        />
      )}
      <InsightsCharts
        query={query}
        specs={buildTracesByDaySpecs(query.data ?? [])}
        empty="No traces in this time range for the selected environments."
      />
    </Box>
  );
}
