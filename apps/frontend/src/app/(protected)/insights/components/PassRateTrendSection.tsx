'use client';

import React from 'react';
import { Box, ToggleButton, ToggleButtonGroup } from '@mui/material';
import { insightsTrendKeys } from '@/constants/query-keys';
import {
  INSIGHTS_TIME_GRAIN_OPTIONS,
  type InsightsFilters,
  type InsightsTimeGrain,
} from '../types';
import {
  buildPassRateTrendQuery,
  buildPassRateTrendSpec,
} from '../utils/insights-charts';
import InsightsCharts, { useResultRows } from './InsightsCharts';

export default function PassRateTrendSection({
  filters,
  timeGrain,
  onTimeGrainChange,
}: {
  filters: InsightsFilters;
  timeGrain: InsightsTimeGrain;
  onTimeGrainChange: (value: InsightsTimeGrain) => void;
}) {
  const query = useResultRows(
    'trend',
    insightsTrendKeys.scope(filters, timeGrain),
    filters,
    ids => buildPassRateTrendQuery(filters, ids, timeGrain)
  );
  return (
    <Box component="section" my={2}>
      <ToggleButtonGroup
        exclusive
        size="small"
        aria-label="Time grain"
        value={timeGrain}
        onChange={(_, value) => value && onTimeGrainChange(value)}
      >
        {INSIGHTS_TIME_GRAIN_OPTIONS.map(value => (
          <ToggleButton key={value} value={value} aria-label={value}>
            {value.charAt(0).toUpperCase() + value.slice(1)}
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
      <InsightsCharts
        query={query}
        specs={[buildPassRateTrendSpec(query.data ?? [], timeGrain)]}
      />
    </Box>
  );
}
