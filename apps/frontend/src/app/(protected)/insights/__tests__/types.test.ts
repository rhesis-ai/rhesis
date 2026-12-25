import {
  cleanRunTags,
  normalizeInsightsFilters,
  resolveInsightsTimeRange,
  timeRangeToStatsParams,
  type InsightsTimeRange,
} from '../types';

describe('resolveInsightsTimeRange', () => {
  it('defaults to always', () => {
    expect(resolveInsightsTimeRange(undefined)).toBe('always');
    expect(resolveInsightsTimeRange('invalid' as InsightsTimeRange)).toBe(
      'always'
    );
  });
});

describe('normalizeInsightsFilters', () => {
  it('migrates legacy months field to time range mode', () => {
    expect(normalizeInsightsFilters({ months: 1, endpointId: 'ep-1' })).toEqual(
      {
        endpointId: 'ep-1',
        groupBy: 'requirement',
        requirementIds: null,
        impactIds: null,
        statusIds: null,
        hasSimulation: null,
        sentMessages: null,
        runFilterMode: 'timeRange',
        timeRange: '1m',
        testRunIds: [],
        includeExperiments: false,
        runTags: [],
      }
    );
  });

  it('migrates legacy useDefaultTestRunWindow to run filter mode', () => {
    expect(
      normalizeInsightsFilters({
        endpointId: 'ep-1',
        useDefaultTestRunWindow: false,
        testRunIds: ['run-1'],
      })
    ).toEqual({
      endpointId: 'ep-1',
      groupBy: 'requirement',
      requirementIds: null,
      impactIds: null,
      statusIds: null,
      hasSimulation: null,
      sentMessages: null,
      runFilterMode: 'testRuns',
      timeRange: 'always',
      testRunIds: ['run-1'],
      includeExperiments: false,
      runTags: [],
    });
  });
});

describe('cleanRunTags', () => {
  it('trims and drops blanks and repeats', () => {
    expect(cleanRunTags([' a ', '', 'b', 'a'])).toEqual(['a', 'b']);
    expect(cleanRunTags(undefined)).toEqual([]);
  });
});

describe('timeRangeToStatsParams', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date('2026-06-24T12:00:00.000Z'));
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it.each<[InsightsTimeRange, object]>([
    ['1m', { months: 1 }],
    ['3m', { months: 3 }],
  ])('maps %s to months param', (range, expected) => {
    expect(timeRangeToStatsParams(range)).toEqual(expected);
  });

  it('maps always to no date bounds', () => {
    expect(timeRangeToStatsParams('always')).toEqual({});
  });

  it('maps 1d to a one-day date range', () => {
    expect(timeRangeToStatsParams('1d')).toEqual({
      start_date: '2026-06-23T12:00:00.000Z',
      end_date: '2026-06-24T12:00:00.000Z',
    });
  });

  it('maps 7d to a seven-day date range', () => {
    expect(timeRangeToStatsParams('7d')).toEqual({
      start_date: '2026-06-17T12:00:00.000Z',
      end_date: '2026-06-24T12:00:00.000Z',
    });
  });
});
