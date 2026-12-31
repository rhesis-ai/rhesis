'use client';

import React from 'react';
import { InsightsFilters } from '../types';
import {
  RequirementInsightColumn,
  isRequirementRowExpandable,
} from '../utils/requirement-insights-utils';
import InsightsCardRow from './InsightsCardRow';
import RequirementColumn from './RequirementColumn';

interface RequirementInsightsRowProps {
  row: RequirementInsightColumn[];
  expanded: boolean;
  onToggle: () => void;
  insightsFilters: InsightsFilters;
}

export default function RequirementInsightsRow({
  row,
  expanded,
  onToggle,
  insightsFilters,
}: RequirementInsightsRowProps) {
  return (
    <InsightsCardRow
      canExpand={isRequirementRowExpandable(row)}
      expanded={expanded}
      onToggle={onToggle}
    >
      {row.map(column => (
        <RequirementColumn
          key={column.id ?? 'none'}
          column={column}
          insightsFilters={insightsFilters}
          expanded={expanded}
        />
      ))}
    </InsightsCardRow>
  );
}
