import type {
  InsightsQuery,
  InsightsRow,
} from '@/utils/api-client/interfaces/insights';
import type {
  ArchitectChartSpec,
  ChartMeasure,
} from '@/utils/architect/charts';
import {
  INSIGHTS_BREAKDOWN_LABELS,
  timeRangeToStatsParams,
  type InsightsBreakdown,
  type InsightsFilters,
  type InsightsTimeGrain,
} from '../types';
import { insightsRunTimeParams } from './requirement-insights-utils';

export type ChartBreakdown = Exclude<InsightsBreakdown, 'requirement'>;

function runFilters(filters: InsightsFilters, ids: string[]) {
  const scope: Record<string, string[]> = {};
  if (ids.length) scope.test_run_ids = ids;
  if (filters.testSetIds.length) scope.test_set_ids = filters.testSetIds;
  return scope;
}

function resultFilters(filters: InsightsFilters, ids: string[]) {
  const scope = runFilters(filters, ids);
  if (filters.requirementIds?.length) {
    scope.requirement_ids = filters.requirementIds;
  }
  if (filters.statusIds?.length) scope.status_ids = filters.statusIds;
  if (filters.impactIds?.length) scope.impact_ids = filters.impactIds;
  return scope;
}

const passRate: ChartMeasure = { key: 'pass_rate', kind: 'rate' };

export function buildPassRateTrendQuery(
  filters: InsightsFilters,
  ids: string[],
  grain: InsightsTimeGrain
): InsightsQuery {
  return {
    entity: 'test_result',
    group_by: ['period'],
    measures: [passRate.key],
    time_grain: grain,
    order_by: ['period'],
    filters: resultFilters(filters, ids),
    ...insightsRunTimeParams(filters),
  };
}

export function buildPassRateTrendSpec(
  rows: InsightsRow[],
  grain: InsightsTimeGrain
): ArchitectChartSpec {
  return {
    title: `Pass rate by ${grain}`,
    entity: 'test_result',
    chart_type: 'line',
    time_grain: grain,
    x: 'period',
    measures: [passRate],
    rows,
  };
}

export function buildBreakdownQuery(
  filters: InsightsFilters,
  ids: string[],
  dimension: ChartBreakdown
): InsightsQuery {
  return {
    entity: 'test_result',
    group_by: [dimension],
    measures: [passRate.key],
    order_by: [passRate.key],
    filters: resultFilters(filters, ids),
    ...insightsRunTimeParams(filters),
  };
}

export function buildBreakdownSpec(
  rows: InsightsRow[],
  dimension: ChartBreakdown,
  endpointName?: string
): ArchitectChartSpec {
  return {
    title: `Pass rate by ${INSIGHTS_BREAKDOWN_LABELS[dimension].toLowerCase()}`,
    entity: 'test_result',
    chart_type: 'horizontal_bar',
    x: dimension,
    measures: [passRate],
    ...(dimension === 'endpoint' && endpointName
      ? { focus: [endpointName] }
      : {}),
    rows,
  };
}

const runMeasures: ChartMeasure[] = [
  { key: 'completion_rate', kind: 'rate' },
  { key: 'avg_duration_ms', kind: 'duration' },
  { key: 'p95_duration_ms', kind: 'duration' },
];

export function buildTestRunsQuery(
  filters: InsightsFilters,
  ids = filters.testRunIds
): InsightsQuery {
  const scope = runFilters(filters, ids);
  if (filters.endpointId) scope.endpoint_ids = [filters.endpointId];
  return {
    entity: 'test_run',
    group_by: ['test_set'],
    measures: runMeasures.map(m => m.key),
    order_by: ['test_set'],
    filters: scope,
    ...insightsRunTimeParams(filters),
  };
}

export function buildTestRunsSpecs(rows: InsightsRow[]): ArchitectChartSpec[] {
  const base = {
    entity: 'test_run',
    chart_type: 'horizontal_bar' as const,
    x: 'test_set',
    rows,
  };
  return [
    {
      ...base,
      title: 'Completion rate by test set',
      measures: runMeasures.filter(m => m.kind === 'rate'),
    },
    {
      ...base,
      title: 'Run duration by test set',
      measures: runMeasures.filter(m => m.kind === 'duration'),
    },
  ];
}

// Project-scoped server-side (X-Project-Id -> trace project_isolation RLS). No
// time range or endpoint: it asks whether the project has any traces at all.
export function buildTraceEnvironmentsQuery(): InsightsQuery {
  return { entity: 'trace', group_by: ['environment'], measures: ['count'] };
}

export function extractTraceEnvironments(rows: InsightsRow[]) {
  const names = new Set<string>();
  for (const { environment } of rows) {
    if (typeof environment === 'string' && environment.trim()) {
      names.add(environment);
    }
  }
  return {
    hasProjectTraces: rows.some(row => Number(row.count) > 0),
    environmentOptions: Array.from(names),
  };
}

const traceMeasures: ChartMeasure[] = [
  { key: 'p95_duration_ms', kind: 'duration' },
  { key: 'cost_usd', kind: 'currency' },
  { key: 'error_rate', kind: 'rate' },
];

export function buildTracesByDayQuery(
  filters: Pick<InsightsFilters, 'timeRange' | 'environments'>
): InsightsQuery {
  return {
    entity: 'trace',
    group_by: ['period'],
    time_grain: 'day',
    measures: traceMeasures.map(m => m.key),
    order_by: ['period'],
    filters: filters.environments.length
      ? { environments: filters.environments }
      : {},
    ...timeRangeToStatsParams(filters.timeRange),
  };
}

export function buildTracesByDaySpecs(
  rows: InsightsRow[]
): ArchitectChartSpec[] {
  const titles: Record<string, string> = {
    p95_duration_ms: 'p95 latency by day',
    cost_usd: 'LLM cost by day',
    error_rate: 'Trace error rate by day',
  };
  return traceMeasures.map(measure => ({
    title: titles[measure.key],
    entity: 'trace',
    chart_type: 'line',
    time_grain: 'day',
    x: 'period',
    measures: [measure],
    rows,
  }));
}
