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

const grainLabels: Record<InsightsTimeGrain, string> = {
  day: 'Daily',
  week: 'Weekly',
  month: 'Monthly',
  quarter: 'Quarterly',
  year: 'Yearly',
};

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
          <ToggleButton key={value} value={value}>
            {grainLabels[value]}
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
