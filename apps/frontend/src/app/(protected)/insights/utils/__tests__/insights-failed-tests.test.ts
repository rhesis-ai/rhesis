import {
  insightsTestsQuery,
  buildInsightsFailedTestsUrl,
  formatInsightsFailedTestsBanner,
  formatInsightsRunFilterLabel,
  formatInsightsSummaryDetail,
  formatInsightsTimeRangeLabel,
  parseInsightsFailedTestsSearchParams,
} from '../insights-failed-tests';

describe('insights-failed-tests', () => {
  it('builds tests URL with time range scope', () => {
    expect(
      buildInsightsFailedTestsUrl({
        endpointId: 'ep-1',
        runFilterMode: 'timeRange',
        timeRange: '1m',
        testRunIds: [],
        includeExperiments: false,
        includeDevRuns: false,
        runTags: [],
      })
    ).toBe(
      '/tests?failedFromInsights=1&endpointId=ep-1&runFilterMode=timeRange&timeRange=1m'
    );
  });

  it('carries experiment and development runs through the tests URL', () => {
    const url = buildInsightsFailedTestsUrl({
      endpointId: 'ep-1',
      runFilterMode: 'timeRange',
      timeRange: '1m',
      testRunIds: [],
      includeExperiments: true,
      includeDevRuns: true,
      runTags: [],
    });
    expect(url).toContain('includeExperiments=1');
    const parsed = parseInsightsFailedTestsSearchParams(
      new URLSearchParams(url.split('?')[1])
    );
    expect(parsed?.includeExperiments).toBe(true);
    expect(url).toContain('includeDevRuns=1');
    expect(parsed?.includeDevRuns).toBe(true);
  });

  it('carries run tags through the tests URL, commas included', () => {
    const url = buildInsightsFailedTestsUrl({
      endpointId: 'ep-1',
      runFilterMode: 'timeRange',
      timeRange: '1m',
      testRunIds: [],
      includeExperiments: false,
      includeDevRuns: false,
      runTags: ['release 2.3', 'eu, de'],
    });
    expect(url).toContain('runTag=release+2.3&runTag=eu%2C+de');
    const parsed = parseInsightsFailedTestsSearchParams(
      new URLSearchParams(url.split('?')[1])
    );
    expect(parsed?.runTags).toEqual(['release 2.3', 'eu, de']);
  });

  it('builds tests URL with custom test run scope', () => {
    expect(
      buildInsightsFailedTestsUrl({
        endpointId: 'ep-1',
        runFilterMode: 'testRuns',
        timeRange: '1m',
        testRunIds: ['run-1', 'run-2'],
        includeExperiments: false,
        includeDevRuns: false,
        runTags: [],
      })
    ).toBe(
      '/tests?failedFromInsights=1&endpointId=ep-1&runFilterMode=testRuns&testRunIds=run-1%2Crun-2'
    );
  });

  it('builds tests URL for all test runs with an empty testRunIds param', () => {
    expect(
      buildInsightsFailedTestsUrl({
        endpointId: 'ep-1',
        runFilterMode: 'testRuns',
        timeRange: '1m',
        testRunIds: [],
        includeExperiments: false,
        includeDevRuns: false,
        runTags: [],
      })
    ).toBe(
      '/tests?failedFromInsights=1&endpointId=ep-1&runFilterMode=testRuns&testRunIds='
    );
  });

  it('parses all-runs testRuns URLs with empty testRunIds', () => {
    const params = new URLSearchParams(
      'failedFromInsights=1&endpointId=ep-1&runFilterMode=testRuns&testRunIds='
    );
    expect(parseInsightsFailedTestsSearchParams(params)).toEqual({
      endpointId: 'ep-1',
      runFilterMode: 'testRuns',
      timeRange: 'always',
      testRunIds: [],
      includeExperiments: false,
      includeDevRuns: false,
      runTags: [],
      outcome: 'failed',
    });
  });

  it('builds tests URL with requirement metric scope', () => {
    expect(
      buildInsightsFailedTestsUrl(
        {
          endpointId: 'ep-1',
          runFilterMode: 'timeRange',
          timeRange: '1m',
          testRunIds: [],
          includeExperiments: false,
          includeDevRuns: false,
          runTags: [],
        },
        {
          requirementId: 'beh-1',
          requirementName: 'Safety',
          metricName: 'Toxicity',
        }
      )
    ).toBe(
      '/tests?failedFromInsights=1&endpointId=ep-1&runFilterMode=timeRange&timeRange=1m&requirementId=beh-1&requirementName=Safety&metric=Toxicity'
    );
  });

  it('builds tests URL with all-outcome dimension scope', () => {
    expect(
      buildInsightsFailedTestsUrl(
        {
          endpointId: 'ep-1',
          runFilterMode: 'timeRange',
          timeRange: '1m',
          testRunIds: [],
          includeExperiments: false,
          includeDevRuns: false,
          runTags: [],
        },
        {
          requirementId: 'beh-1',
          requirementName: 'Safety',
          topicId: 'topic-1',
          topicName: 'Claims',
          outcome: 'all',
        }
      )
    ).toBe(
      '/tests?failedFromInsights=1&endpointId=ep-1&runFilterMode=timeRange&timeRange=1m&requirementId=beh-1&requirementName=Safety&topicId=topic-1&topic=Claims&outcome=all'
    );
  });

  it('parses insights failed tests search params', () => {
    const params = new URLSearchParams(
      'failedFromInsights=1&endpointId=ep-1&runFilterMode=testRuns&testRunIds=run-1,run-2&requirementId=b1&metric=m1&topicId=tid1&topic=t1&requirementName=Beh'
    );
    expect(parseInsightsFailedTestsSearchParams(params)).toEqual({
      endpointId: 'ep-1',
      runFilterMode: 'testRuns',
      timeRange: 'always',
      testRunIds: ['run-1', 'run-2'],
      includeExperiments: false,
      includeDevRuns: false,
      runTags: [],
      requirementId: 'b1',
      requirementName: 'Beh',
      metricName: 'm1',
      topicId: 'tid1',
      topicName: 't1',
      outcome: 'failed',
    });
  });

  it('parses legacy timeRange URLs as time range mode', () => {
    const params = new URLSearchParams(
      'failedFromInsights=1&endpointId=ep-1&timeRange=7d'
    );
    expect(parseInsightsFailedTestsSearchParams(params)).toEqual({
      endpointId: 'ep-1',
      runFilterMode: 'timeRange',
      timeRange: '7d',
      testRunIds: [],
      includeExperiments: false,
      includeDevRuns: false,
      runTags: [],
      outcome: 'failed',
    });
  });

  it('returns null when query flag is missing', () => {
    const params = new URLSearchParams(
      'endpointId=ep-1&runFilterMode=timeRange&timeRange=1m'
    );
    expect(parseInsightsFailedTestsSearchParams(params)).toBeNull();
  });

  it('formats run filter labels', () => {
    expect(
      formatInsightsRunFilterLabel({
        runFilterMode: 'timeRange',
        timeRange: '1m',
        testRunIds: [],
      })
    ).toBe('the last 1 month');
    expect(
      formatInsightsRunFilterLabel({
        runFilterMode: 'testRuns',
        timeRange: '1m',
        testRunIds: [],
      })
    ).toBe('all test runs');
    expect(formatInsightsTimeRangeLabel('1d')).toBe('1 day');
    expect(
      formatInsightsRunFilterLabel({
        runFilterMode: 'timeRange',
        timeRange: '1m',
        testRunIds: [],
        runTags: ['release 2.3'],
      })
    ).toBe('runs tagged "release 2.3" in the last 1 month');
    expect(
      formatInsightsRunFilterLabel({
        runFilterMode: 'timeRange',
        timeRange: 'always',
        testRunIds: [],
        runTags: ['release 2.3', 'release 2.4'],
      })
    ).toBe('all runs tagged "release 2.3" or "release 2.4"');
  });

  it('formats summary detail with test results wording', () => {
    expect(formatInsightsSummaryDetail(10, 20, 10)).toBe(
      '(10/20 test results passed, 10/20 failed)'
    );
  });

  it('formats banner for metric drill-down', () => {
    expect(
      formatInsightsFailedTestsBanner(
        {
          endpointId: 'ep-1',
          runFilterMode: 'timeRange',
          timeRange: '1m',
          testRunIds: [],
          includeExperiments: false,
          includeDevRuns: false,
          runTags: [],
          requirementName: 'Safety',
          metricName: 'Toxicity',
        },
        3,
        'My Endpoint'
      )
    ).toContain('Toxicity');
    expect(
      formatInsightsFailedTestsBanner(
        {
          endpointId: 'ep-1',
          runFilterMode: 'timeRange',
          timeRange: '1m',
          testRunIds: [],
          includeExperiments: false,
          includeDevRuns: false,
          runTags: [],
          requirementName: 'Safety',
          metricName: 'Toxicity',
        },
        3,
        'My Endpoint'
      )
    ).toContain('3 test cases');
  });

  it('formats banner for all-outcome topic drill-down', () => {
    expect(
      formatInsightsFailedTestsBanner(
        {
          endpointId: 'ep-1',
          runFilterMode: 'timeRange',
          timeRange: '1m',
          testRunIds: [],
          includeExperiments: false,
          includeDevRuns: false,
          runTags: [],
          requirementName: 'Safety',
          topicName: 'Claims',
          outcome: 'all',
        },
        5,
        'My Endpoint'
      )
    ).toContain('for topic "Claims"');
    expect(
      formatInsightsFailedTestsBanner(
        {
          endpointId: 'ep-1',
          runFilterMode: 'testRuns',
          timeRange: '1m',
          testRunIds: ['run-1'],
          includeExperiments: false,
          includeDevRuns: false,
          runTags: [],
          requirementName: 'Safety',
          metricName: 'Toxicity',
          outcome: 'all',
        },
        5,
        'My Endpoint'
      )
    ).toContain('evaluated for "Toxicity"');
  });
});

describe('insightsTestsQuery', () => {
  const filters = {
    endpointId: 'ep-1',
    runFilterMode: 'timeRange' as const,
    timeRange: 'always' as const,
    testRunIds: [],
    includeExperiments: true,
    includeDevRuns: true,
    runTags: [],
  };
  const runs = {
    tags: [],
    include_experiments: true,
    include_dev_runs: true,
  };

  it('asks for the failed tests by default', () => {
    expect(insightsTestsQuery(filters)).toEqual({
      entity: 'test_result',
      outcome: 'fail',
      filters: { endpoint_ids: ['ep-1'] },
      runs,
    });
  });

  it('narrows to the row that was clicked', () => {
    expect(
      insightsTestsQuery({
        ...filters,
        metricName: 'Accuracy',
        requirementId: 'req-1',
        outcome: 'all',
      })
    ).toEqual({
      entity: 'metric',
      outcome: 'all',
      filters: {
        endpoint_ids: ['ep-1'],
        requirement_ids: ['req-1'],
        metric_names: ['Accuracy'],
      },
      runs,
    });
  });
});
