import { DEFAULT_INSIGHTS_FILTERS } from '../../types';
import {
  buildBreakdownQuery,
  buildBreakdownSpec,
  buildPassRateTrendQuery,
  buildPassRateTrendSpec,
  buildTestRunsQuery,
  buildTestRunsSpecs,
  buildTraceEnvironmentsQuery,
  buildTracesByDayQuery,
  buildTracesByDaySpecs,
  extractTraceEnvironments,
} from '../insights-charts';

const filters = {
  ...DEFAULT_INSIGHTS_FILTERS,
  endpointId: 'endpoint',
  testSetIds: ['set'],
  testRunIds: ['run'],
  environments: ['qa'],
  timeRange: '1m' as const,
};
const scope = { test_run_ids: ['run'], test_set_ids: ['set'] };
const rows = [{ period: '2026-01-01', pass_rate: 72.345 }];
const measures = [{ key: 'pass_rate', kind: 'rate' }];

it('uses the resolved run scope and passes the weekly rates through', () => {
  expect(buildPassRateTrendQuery(filters, ['run'], 'week')).toEqual({
    entity: 'test_result',
    group_by: ['period'],
    measures: ['pass_rate'],
    time_grain: 'week',
    order_by: ['period'],
    months: 1,
    filters: scope,
  });
  const spec = buildPassRateTrendSpec(rows, 'week');
  expect(spec.rows).toBe(rows);
  expect(spec).toEqual({
    title: 'Pass rate by week',
    entity: 'test_result',
    chart_type: 'line',
    x: 'period',
    time_grain: 'week',
    measures,
    rows,
  });
});

it.each(['topic', 'category', 'test_set', 'endpoint'] as const)(
  'scopes the %s breakdown and highlights only an endpoint comparison',
  dimension => {
    const comparison = dimension === 'endpoint';
    expect(buildBreakdownQuery(filters, ['run'], dimension)).toEqual({
      entity: 'test_result',
      group_by: [dimension],
      measures: ['pass_rate'],
      order_by: ['pass_rate'],
      months: 1,
      filters: scope,
    });
    const data = [{ [dimension]: 'Assistant', pass_rate: 45.7 }];
    expect(buildBreakdownSpec(data, dimension, 'Assistant')).toEqual({
      entity: 'test_result',
      chart_type: 'horizontal_bar',
      title: `Pass rate by ${dimension.replace('_', ' ')}`,
      x: dimension,
      measures,
      rows: data,
      ...(comparison ? { focus: ['Assistant'] } : {}),
    });
  }
);

it('leaves the time range out when runs are picked by hand', () => {
  const picked = { ...filters, runFilterMode: 'testRuns' as const };
  for (const query of [
    buildPassRateTrendQuery(picked, ['run'], 'week'),
    buildBreakdownQuery(picked, ['run'], 'topic'),
    buildTestRunsQuery(picked, ['run']),
  ]) {
    expect(query).not.toHaveProperty('months');
    expect(query.filters).toMatchObject(scope);
  }
});

it('splits the run response by unit without changing missing durations', () => {
  expect(buildTestRunsQuery(filters)).toEqual({
    entity: 'test_run',
    group_by: ['test_set'],
    order_by: ['test_set'],
    measures: ['completion_rate', 'avg_duration_ms', 'p95_duration_ms'],
    months: 1,
    filters: { ...scope, endpoint_ids: ['endpoint'] },
  });
  const base = {
    entity: 'test_run',
    chart_type: 'horizontal_bar',
    x: 'test_set',
    rows: [{ test_set: 'Safety', completion_rate: 50, avg_duration_ms: null }],
  };
  expect(buildTestRunsSpecs(base.rows)).toEqual([
    {
      ...base,
      title: 'Completion rate by test set',
      measures: [{ key: 'completion_rate', kind: 'rate' }],
    },
    {
      ...base,
      title: 'Run duration by test set',
      measures: [
        { key: 'avg_duration_ms', kind: 'duration' },
        { key: 'p95_duration_ms', kind: 'duration' },
      ],
    },
  ]);
});

it('discovers traces independently of environment names and window', () => {
  expect(buildTraceEnvironmentsQuery()).toEqual({
    entity: 'trace',
    group_by: ['environment'],
    measures: ['count'],
  });
  expect(extractTraceEnvironments([{ count: 2, environment: null }])).toEqual({
    hasProjectTraces: true,
    environmentOptions: [],
  });
  const row = { count: 1, environment: 'qa' };
  expect(extractTraceEnvironments([row, row]).environmentOptions).toEqual([
    'qa',
  ]);
});

it('keeps production traces and separates latency, cost and error rates', () => {
  expect(buildTracesByDayQuery(filters)).toEqual({
    entity: 'trace',
    group_by: ['period'],
    order_by: ['period'],
    time_grain: 'day',
    measures: ['p95_duration_ms', 'cost_usd', 'error_rate'],
    filters: { environments: ['qa'] },
    months: 1,
  });
  const base = {
    entity: 'trace',
    chart_type: 'line',
    x: 'period',
    time_grain: 'day',
    rows: [{ period: '2026-01-01', cost_usd: 0.00034, error_rate: 1.2 }],
  };
  expect(buildTracesByDaySpecs(base.rows)).toEqual([
    {
      ...base,
      title: 'p95 latency by day',
      measures: [{ key: 'p95_duration_ms', kind: 'duration' }],
    },
    {
      ...base,
      title: 'LLM cost by day',
      measures: [{ key: 'cost_usd', kind: 'currency' }],
    },
    {
      ...base,
      title: 'Trace error rate by day',
      measures: [{ key: 'error_rate', kind: 'rate' }],
    },
  ]);
});

it('sends exact UTC bounds for short trace windows', () => {
  jest.useFakeTimers();
  try {
    jest.setSystemTime(new Date('2026-06-24T12:00:00.000Z'));
    const query = buildTracesByDayQuery({ ...filters, timeRange: '7d' });
    expect(query).toMatchObject({
      start_date: '2026-06-17T12:00:00.000Z',
      end_date: '2026-06-24T12:00:00.000Z',
    });
    expect(query.months).toBeUndefined();
  } finally {
    jest.useRealTimers();
  }
});
