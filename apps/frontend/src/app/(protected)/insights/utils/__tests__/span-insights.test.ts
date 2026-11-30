import {
  SPAN_GROUP,
  SPAN_SOURCE,
  buildSpanInsightsQueries,
  spanBreakdownItems,
  spanMetricNames,
} from '../span-insights';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';

const filters = {
  ...DEFAULT_INSIGHTS_FILTERS,
  endpointId: 'endpoint-1',
  testRunIds: ['run-1'],
  timeRange: '1m' as const,
};

describe('buildSpanInsightsQueries', () => {
  it('lists the metrics, and breaks the chosen one down on the metric_unit entity', () => {
    const queries = buildSpanInsightsQueries({
      filters,
      source: SPAN_SOURCE.TESTS,
      groupBy: SPAN_GROUP.AGENT,
      metric: 'Refund Policy',
    });
    expect(queries.metrics).toMatchObject({
      entity: 'metric_unit',
      group_by: ['metric'],
      months: 1,
    });
    expect(queries.breakdown).toEqual({
      entity: 'metric_unit',
      group_by: ['agent'],
      measures: ['passed', 'failed', 'not_applicable'],
      months: 1,
      filters: {
        sources: ['test'],
        endpoint_ids: ['endpoint-1'],
        test_run_ids: ['run-1'],
        metric_names: ['Refund Policy'],
      },
    });
  });

  it('narrows production results by time only, and both by nothing else', () => {
    const production = buildSpanInsightsQueries({
      filters,
      source: SPAN_SOURCE.PRODUCTION,
      groupBy: SPAN_GROUP.SPAN_NAME,
      metric: 'Refund Policy',
    });
    expect(production.breakdown?.filters).toEqual({
      sources: ['trace'],
      metric_names: ['Refund Policy'],
    });
    const both = buildSpanInsightsQueries({
      filters,
      source: SPAN_SOURCE.BOTH,
      groupBy: SPAN_GROUP.SPAN_NAME,
      metric: null,
    });
    expect(both.metrics.filters).toEqual({});
    expect(both.breakdown).toBeUndefined();
  });
});

describe('span breakdown rows', () => {
  it('puts the worst pass rate first and groups with no verdict last', () => {
    const items = spanBreakdownItems(
      [
        { span_name: 'lookup_order', passed: 9, failed: 1, not_applicable: 0 },
        { span_name: null, passed: 0, failed: 0, not_applicable: 3 },
        { span_name: 'issue_refund', passed: 2, failed: 7, not_applicable: 1 },
      ],
      SPAN_GROUP.SPAN_NAME
    );
    expect(items.map(i => i.name)).toEqual([
      'issue_refund',
      'lookup_order',
      'Unnamed span',
    ]);
    expect(items[0]).toMatchObject({ passed: 2, failed: 7, notApplicable: 1 });
    expect(items[2].passRate).toBeNull();
  });

  it('reads the metric names the picker offers', () => {
    expect(
      spanMetricNames([{ metric: 'A' }, { metric: null }, { metric: 'B' }])
    ).toEqual(['A', 'B']);
  });
});
