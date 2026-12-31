import {
  SPAN_GROUP,
  SPAN_SOURCE,
  buildSpanInsightsQueries,
  spanGroupItems,
  spanSummaryStats,
} from '../span-insights';
import { DEFAULT_INSIGHTS_FILTERS } from '../../types';

const filters = {
  ...DEFAULT_INSIGHTS_FILTERS,
  endpointId: 'endpoint-1',
  testRunIds: ['run-1'],
  timeRange: '1m' as const,
};

describe('buildSpanInsightsQueries', () => {
  it('asks for the totals, the groups, and the metrics in each group', () => {
    const queries = buildSpanInsightsQueries({
      filters,
      source: SPAN_SOURCE.TESTS,
      groupBy: SPAN_GROUP.AGENT,
    });
    const scope = {
      sources: ['test'],
      endpoint_ids: ['endpoint-1'],
      test_run_ids: ['run-1'],
    };
    expect(queries.summary).toEqual({
      entity: 'metric_unit',
      group_by: [],
      measures: ['passed', 'failed', 'not_applicable'],
      months: 1,
      filters: scope,
      runs: { include_dev_runs: false, include_production: true },
    });
    expect(queries.breakdown).toMatchObject({ group_by: ['agent'] });
    // Metric is a breakdown here, not a filter, so no query narrows to one.
    expect(queries.metrics).toMatchObject({ group_by: ['agent', 'metric'] });
    expect(queries.breakdown?.filters).toEqual(scope);
  });

  it('narrows production results by time only, and both by nothing else', () => {
    const production = buildSpanInsightsQueries({
      filters,
      source: SPAN_SOURCE.PRODUCTION,
      groupBy: SPAN_GROUP.SPAN_NAME,
    });
    expect(production.breakdown?.filters).toEqual({ sources: ['trace'] });

    const both = buildSpanInsightsQueries({
      filters,
      source: SPAN_SOURCE.BOTH,
      groupBy: SPAN_GROUP.SPAN_NAME,
    });
    expect(both.summary?.filters).toEqual({});
  });

  it.each(Object.values(SPAN_SOURCE))(
    'leaves development runs out of %s, unless they are included',
    source => {
      const runs = (includeDevRuns: boolean) =>
        buildSpanInsightsQueries({
          filters: { ...filters, includeDevRuns },
          source,
          groupBy: SPAN_GROUP.AGENT,
        }).summary?.runs;
      expect(runs(false)).toEqual({
        include_dev_runs: false,
        include_production: true,
      });
      expect(runs(true)).toBeUndefined();
    }
  );
});

describe('span breakdown rows', () => {
  it('puts the worst pass rate first and groups with no verdict last', () => {
    const items = spanGroupItems(
      [
        { span_name: 'lookup_order', passed: 9, failed: 1, not_applicable: 0 },
        { span_name: null, passed: 0, failed: 0, not_applicable: 3 },
        { span_name: 'issue_refund', passed: 2, failed: 7, not_applicable: 1 },
      ],
      [],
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
});

describe('spanSummaryStats', () => {
  it('counts only the units that reached a verdict', () => {
    expect(
      spanSummaryStats([{ passed: 9, failed: 1, not_applicable: 5 }])
    ).toEqual({ total: 10, passed: 9, failed: 1, pass_rate: 90 });
  });

  it('is null with no row, and has no rate when nothing was judged', () => {
    expect(spanSummaryStats([])).toBeNull();
    expect(spanSummaryStats([{ passed: 0, failed: 0 }])?.pass_rate).toBeNull();
    expect(spanSummaryStats([{ passed: 0, failed: 2 }])?.pass_rate).toBe(0);
  });
});

describe('the metrics of a group', () => {
  it('go with their group, worst first', () => {
    const items = spanGroupItems(
      [
        { agent: 'claims', passed: 10, failed: 10 },
        { agent: null, passed: 4, failed: 0 },
        { agent: 'billing', passed: 1, failed: 0 },
      ],
      [
        { agent: 'claims', metric: 'Politeness', passed: 9, failed: 1 },
        { agent: 'claims', metric: 'Refund Policy', passed: 1, failed: 9 },
        { agent: null, metric: 'Politeness', passed: 4, failed: 0 },
      ],
      SPAN_GROUP.AGENT
    );
    expect(
      Object.fromEntries(items.map(i => [i.name, i.metrics.map(m => m.name)]))
    ).toEqual({
      claims: ['Refund Policy', 'Politeness'],
      'No agent': ['Politeness'],
      billing: [],
    });
  });
});
