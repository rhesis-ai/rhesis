'use client';

import React from 'react';
import { Box, Typography } from '@mui/material';
import {
  DimensionItem,
  RequirementInsightColumn,
} from '../utils/requirement-insights-utils';
import { InsightsFilters } from '../types';
import {
  buildInsightsFailedTestsUrl,
  InsightsFailedTestsScope,
} from '../utils/insights-failed-tests';
import InsightsRateRow from './InsightsRateRow';
import InsightsSectionLabel from './InsightsSectionLabel';

/** The column the rows sit in: what a drill-down is scoped to. */
export type InsightsColumnScope = Pick<
  RequirementInsightColumn,
  'id' | 'name' | 'groupBy'
>;

/** The drill-down scope for a column; none for the "No impact" / "No parent" group. */
export function columnScope(
  column: InsightsColumnScope
): InsightsFailedTestsScope | null {
  if (column.id === null) return null;
  switch (column.groupBy) {
    case 'requirement':
      return { requirementId: column.id, requirementName: column.name };
    case 'impact':
      return { impactId: column.id, impactName: column.name };
    case 'parent':
      return {
        requirementParentId: column.id,
        requirementParentName: column.name,
      };
  }
}

interface DimensionRowsProps {
  items: DimensionItem[];
  insightsFilters: InsightsFilters;
  column: InsightsColumnScope;
  dimension: 'metric' | 'topic';
}

function DimensionRows({
  items,
  insightsFilters,
  column,
  dimension,
}: DimensionRowsProps) {
  // The null group can't be asked for by id, so its rows only display.
  const scope = columnScope(column);
  const isClickable = (item: DimensionItem) => scope !== null && item.total > 0;

  if (items.length === 0) {
    return (
      <Typography variant="body2" color="text.secondary">
        No data
      </Typography>
    );
  }

  const openTestsForDimension = (item: DimensionItem) => {
    if (scope === null) return;
    const url = buildInsightsFailedTestsUrl(insightsFilters, {
      ...scope,
      outcome: 'all',
      ...(dimension === 'metric'
        ? { metricName: item.name }
        : { topicId: item.id, topicName: item.name }),
    });
    window.open(url, '_blank', 'noopener,noreferrer');
  };

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      {items.map(item => (
        <InsightsRateRow
          key={item.id ?? item.name}
          name={item.name}
          passRate={item.total === 0 ? null : item.pass_rate}
          onOpen={
            isClickable(item) ? () => openTestsForDimension(item) : undefined
          }
        />
      ))}
    </Box>
  );
}

interface RequirementListProps {
  items: DimensionItem[];
  insightsFilters: InsightsFilters;
  column: InsightsColumnScope;
}

export function RequirementMetricList({
  items,
  insightsFilters,
  column,
}: RequirementListProps) {
  if (items.length === 0) return null;

  return (
    <Box>
      <InsightsSectionLabel>Metrics</InsightsSectionLabel>
      <DimensionRows
        items={items}
        insightsFilters={insightsFilters}
        column={column}
        dimension="metric"
      />
    </Box>
  );
}

export function RequirementTopicList({
  items,
  insightsFilters,
  column,
}: RequirementListProps) {
  if (items.length === 0) return null;

  return (
    <Box>
      <InsightsSectionLabel>Topics</InsightsSectionLabel>
      <DimensionRows
        items={items}
        insightsFilters={insightsFilters}
        column={column}
        dimension="topic"
      />
    </Box>
  );
}
