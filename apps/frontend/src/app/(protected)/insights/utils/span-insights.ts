import type {
  InsightsQuery,
  InsightsQueryRequest,
  InsightsRow,
} from '@/utils/api-client/interfaces/insights';
import { passRate } from '@/constants/outcomes';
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

/** The `metric_unit` dimensions the view breaks a metric down by. */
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

type SpanFilters = Pick<
  InsightsFilters,
  'endpointId' | 'testRunIds' | 'timeRange'
> &
  Partial<Pick<InsightsFilters, 'testSetIds' | 'environments'>>;

/**
 * The filters for one source. Tests are narrowed to the page's endpoint and runs;
 * production results are narrowed by time and environment,
 * and "both" drops the endpoint too.
 */
function sourceFilters(
  source: SpanSource,
  filters: SpanFilters
): Record<string, string[]> {
  const environment: Record<string, string[]> = {};
  if (filters.environments?.length) {
    environment.environments = filters.environments;
  }
  if (source === SPAN_SOURCE.PRODUCTION) {
    return { sources: [RESULT_SOURCE.TRACE], ...environment };
  }
  if (source === SPAN_SOURCE.BOTH) return environment;
  return {
    sources: [RESULT_SOURCE.TEST],
    ...(filters.testSetIds?.length ? { test_set_ids: filters.testSetIds } : {}),
    ...(filters.endpointId ? { endpoint_ids: [filters.endpointId] } : {}),
    ...(filters.testRunIds.length > 0
      ? { test_run_ids: filters.testRunIds }
      : {}),
  };
}

/**
 * Two `metric_unit` queries: the per-unit metrics with results in scope, for the metric
 * picker, and the chosen metric's units broken down by the chosen dimension.
 */
export function buildSpanInsightsQueries({
  filters,
  source,
  groupBy,
  metric,
}: {
  filters: SpanFilters;
  source: SpanSource;
  groupBy: SpanGroup;
  metric: string | null;
}): InsightsQueryRequest {
  const scope: Pick<
    InsightsQuery,
    'filters' | 'months' | 'start_date' | 'end_date'
  > = {
    filters: sourceFilters(source, filters),
    ...timeRangeToStatsParams(filters.timeRange),
  };
  return {
    metrics: {
      entity: 'metric_unit',
      group_by: ['metric'],
      measures: ['count'],
      order_by: ['metric'],
      ...scope,
    },
    ...(metric
      ? {
          breakdown: {
            entity: 'metric_unit',
            group_by: [groupBy],
            measures: MEASURES,
            ...scope,
            filters: { ...scope.filters, metric_names: [metric] },
          },
        }
      : {}),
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

/** The metric names the picker offers, in the order the query returned them. */
export function spanMetricNames(rows: InsightsRow[]): string[] {
  return rows.flatMap(row =>
    typeof row.metric === 'string' && row.metric ? [row.metric] : []
  );
}

/** One item per group, worst pass rate first; groups with no verdict at all go last. */
export function spanBreakdownItems(
  rows: InsightsRow[],
  groupBy: SpanGroup
): SpanBreakdownItem[] {
  return rows
    .map(row => {
      const value = row[groupBy];
      const passed = Number(row.passed ?? 0);
      const failed = Number(row.failed ?? 0);
      return {
        name:
          typeof value === 'string' && value ? value : NO_VALUE_LABEL[groupBy],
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
