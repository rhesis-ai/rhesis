'use client';

import React from 'react';
import { insightsTestRunKeys } from '@/constants/query-keys';
import type { InsightsFilters } from '../types';
import {
  buildTestRunsQuery,
  buildTestRunsSpecs,
} from '../utils/insights-charts';
import InsightsCharts, { useResultRows } from './InsightsCharts';

export default function TestRunsInsightsSection({
  filters,
}: {
  filters: InsightsFilters;
}) {
  const query = useResultRows(
    'testRuns',
    insightsTestRunKeys.scope(filters),
    filters,
    ids => buildTestRunsQuery(filters, ids)
  );
  return (
    <InsightsCharts
      query={query}
      specs={buildTestRunsSpecs(query.data ?? [])}
    />
  );
}
