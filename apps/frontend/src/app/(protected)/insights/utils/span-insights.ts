import type {
  InsightsQuery,
  InsightsQueryRequest,
  InsightsRow,
} from '@/utils/api-client/interfaces/insights';
import { passRate } from '@/constants/outcomes';
import type { PassFailStats } from '@/utils/api-client/interfaces/test-results';
import { RESULT_SOURCE } from '@/constants/metric-results';
import { timeRangeToStatsParams, type InsightsFilters } from '../types';

/** Which results the by-span view counts: a test run's, production's, or both. */
export const SPAN_SOURCE = {
  TESTS: 'tests',
  PRODUCTION: 'production',
  BOTH: 'both',
} as const;
export type SpanSource = (typeof SPAN_SOURCE)[keyof typeof SPAN_SOURCE];

export const SPAN_SOURCE_OPTIONS: { value: SpanSource; label: string }[] = [
  { value: SPAN_SOURCE.TESTS, label: 'Tests' },
  { value: SPAN_SOURCE.PRODUCTION, label: 'Production' },
  { value: SPAN_SOURCE.BOTH, label: 'Both' },
];

/** The `metric_unit` dimensions the view groups the units by. */
export const SPAN_GROUP = {
  SPAN_NAME: 'span_name',
  AGENT: 'agent',
  SPAN_KIND: 'span_kind',
} as const;
export type SpanGroup = (typeof SPAN_GROUP)[keyof typeof SPAN_GROUP];

export const SPAN_GROUP_OPTIONS: { value: SpanGroup; label: string }[] = [
  { value: SPAN_GROUP.SPAN_NAME, label: 'Span name' },
  { value: SPAN_GROUP.AGENT, label: 'Agent' },
  { value: SPAN_GROUP.SPAN_KIND, label: 'Span kind' },
];

const MEASURES = ['passed', 'failed', 'not_applicable'];

/** Shown for a group whose dimension is empty, e.g. a span outside any agent. */
export const NO_VALUE_LABEL: Record<SpanGroup, string> = {
  span_name: 'Unnamed span',
  agent: 'No agent',
  span_kind: 'Unknown kind',
};

/**
 * The filters for one source. Tests are narrowed to the page's endpoint and runs;
 * production results belong to no endpoint or run, so they are narrowed by time only,
 * and "both" drops the endpoint too.
 */
function sourceFilters(
  source: SpanSource,
  filters: Pick<InsightsFilters, 'endpointId' | 'testRunIds'>
): Record<string, string[]> {
  if (source === SPAN_SOURCE.PRODUCTION) {
    return { sources: [RESULT_SOURCE.TRACE] };
  }
  if (source === SPAN_SOURCE.BOTH) return {};
  return {
    sources: [RESULT_SOURCE.TEST],
    ...(filters.endpointId ? { endpoint_ids: [filters.endpointId] } : {}),
    ...(filters.testRunIds.length > 0
      ? { test_run_ids: filters.testRunIds }
      : {}),
  };
}

/**
 * Three `metric_unit` queries, the same shape the requirement view uses: the totals in
 * scope, the chosen dimension's groups, and each group's metrics. Metric is a breakdown
 * here rather than a filter, so one view answers "which tool fails" and "which metric".
 */
export function buildSpanInsightsQueries({
  filters,
  source,
  groupBy,
}: {
  filters: Pick<
    InsightsFilters,
    'endpointId' | 'testRunIds' | 'timeRange' | 'includeDevRuns'
  >;
  source: SpanSource;
  groupBy: SpanGroup;
}): InsightsQueryRequest {
  const scope: Pick<
    InsightsQuery,
    'filters' | 'runs' | 'months' | 'start_date' | 'end_date'
  > = {
    filters: sourceFilters(source, filters),
    // Production results belong to no run, so keep them; `sources` narrows them.
    ...(filters.includeDevRuns
      ? {}
      : { runs: { include_dev_runs: false, include_production: true } }),
    ...timeRangeToStatsParams(filters.timeRange),
  };
  return {
    summary: {
      entity: 'metric_unit',
      group_by: [],
      measures: MEASURES,
      ...scope,
    },
    breakdown: {
      entity: 'metric_unit',
      group_by: [groupBy],
      measures: MEASURES,
      ...scope,
    },
    metrics: {
      entity: 'metric_unit',
      group_by: [groupBy, 'metric'],
      measures: MEASURES,
      ...scope,
    },
  };
}

export interface SpanBreakdownItem {
  name: string;
  passed: number;
  failed: number;
  notApplicable: number;
  /** Percentage of the units that reached a verdict, or null when none did. */
  passRate: number | null;
}

/** Rows to items, worst pass rate first; those with no verdict at all go last. */
function toItems(
  rows: InsightsRow[],
  nameOf: (row: InsightsRow) => string
): SpanBreakdownItem[] {
  return rows
    .map(row => {
      const passed = Number(row.passed ?? 0);
      const failed = Number(row.failed ?? 0);
      return {
        name: nameOf(row),
        passed,
        failed,
        notApplicable: Number(row.not_applicable ?? 0),
        passRate: passRate(passed, failed),
      };
    })
    .sort((a, b) => {
      if ((a.passRate === null) !== (b.passRate === null)) {
        return a.passRate === null ? 1 : -1;
      }
      return (a.passRate ?? 0) - (b.passRate ?? 0);
    });
}

/** The totals across every unit in scope, for the bar above the groups. */
export function spanSummaryStats(rows: InsightsRow[]): PassFailStats | null {
  const row = rows[0];
  if (!row) return null;
  const passed = Number(row.passed ?? 0);
  const failed = Number(row.failed ?? 0);
  return {
    // Only the units that reached a verdict, as each card counts them.
    total: passed + failed,
    passed,
    failed,
    pass_rate: passRate(passed, failed),
  };
}

/** A row's group, falling back to the label for an empty dimension. */
function groupName(row: InsightsRow, groupBy: SpanGroup): string {
  const value = row[groupBy];
  return typeof value === 'string' && value ? value : NO_VALUE_LABEL[groupBy];
}

export interface SpanGroupItem extends SpanBreakdownItem {
  /** The metrics that judged the group, worst pass rate first. */
  metrics: SpanBreakdownItem[];
}

/** Each group's metrics, keyed by the group's name, worst pass rate first. */
function spanMetricsByGroup(
  rows: InsightsRow[],
  groupBy: SpanGroup
): Map<string, SpanBreakdownItem[]> {
  const byGroup = new Map<string, InsightsRow[]>();
  for (const row of rows) {
    const name = groupName(row, groupBy);
    const group = byGroup.get(name);
    if (group) group.push(row);
    else byGroup.set(name, [row]);
  }
  return new Map(
    [...byGroup].map(([name, groupRows]) => [
      name,
      toItems(groupRows, row =>
        typeof row.metric === 'string' && row.metric
          ? row.metric
          : 'Unnamed metric'
      ),
    ])
  );
}

/** One item per group, worst pass rate first; groups with no verdict at all go last. */
export function spanGroupItems(
  rows: InsightsRow[],
  metricRows: InsightsRow[],
  groupBy: SpanGroup
): SpanGroupItem[] {
  const metrics = spanMetricsByGroup(metricRows, groupBy);
  return toItems(rows, row => groupName(row, groupBy)).map(item => ({
    ...item,
    metrics: metrics.get(item.name) ?? [],
  }));
}

export function isSpanRowExpandable(row: SpanGroupItem[]): boolean {
  return row.some(item => item.metrics.length > 0);
}
