'use client';

import React from 'react';
import { Box, ToggleButton, ToggleButtonGroup } from '@mui/material';
import { insightsBreakdownKeys } from '@/constants/query-keys';
import {
  INSIGHTS_BREAKDOWN_LABELS,
  type InsightsBreakdown,
  type InsightsFilters,
} from '../types';
import {
  buildBreakdownQuery,
  buildBreakdownSpec,
  type ChartBreakdown,
} from '../utils/insights-charts';
import InsightsCharts, { useResultRows } from './InsightsCharts';

interface BreakdownProps {
  filters: InsightsFilters;
  searchQuery: string;
  endpointName?: string;
}

function BreakdownChart({
  filters,
  dimension,
  searchQuery,
  endpointName,
}: BreakdownProps & { dimension: ChartBreakdown }) {
  const query = useResultRows(
    'breakdown',
    insightsBreakdownKeys.scope(filters, dimension),
    filters,
    ids => buildBreakdownQuery(filters, ids, dimension),
    // Comparing endpoints needs the runs of all of them, not just the selected one.
    dimension === 'endpoint' ? { ...filters, endpointId: '' } : filters
  );
  const search = searchQuery.trim().toLowerCase();
  const rows = (query.data ?? []).filter(row =>
    String(row[dimension] ?? '')
      .toLowerCase()
      .includes(search)
  );
  return (
    <InsightsCharts
      query={query}
      specs={[buildBreakdownSpec(rows, dimension, endpointName)]}
    />
  );
}

export default function BreakdownInsightsSection({
  breakdown,
  onBreakdownChange,
  children,
  ...props
}: BreakdownProps & {
  breakdown: InsightsBreakdown;
  onBreakdownChange: (value: InsightsBreakdown) => void;
  children: React.ReactNode;
}) {
  return (
    <Box component="section">
      <ToggleButtonGroup
        exclusive
        size="small"
        aria-label="Break down by"
        value={breakdown}
        onChange={(_, value) => value && onBreakdownChange(value)}
        sx={{ flexWrap: 'wrap', mb: 2 }}
      >
        {Object.entries(INSIGHTS_BREAKDOWN_LABELS).map(([value, label]) => (
          <ToggleButton key={value} value={value} aria-label={label}>
            {label}
          </ToggleButton>
        ))}
      </ToggleButtonGroup>
      {breakdown === 'requirement' ? (
        children
      ) : (
        <BreakdownChart {...props} dimension={breakdown} />
      )}
    </Box>
  );
}
