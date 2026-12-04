import {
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
      })
    ).toBe(
      '/tests?failedFromInsights=1&endpointId=ep-1&runFilterMode=timeRange&timeRange=1m'
    );
  });

  it('carries includeExperiments through the tests URL', () => {
    const url = buildInsightsFailedTestsUrl({
      endpointId: 'ep-1',
      runFilterMode: 'timeRange',
      timeRange: '1m',
      testRunIds: [],
      includeExperiments: true,
    });
    expect(url).toContain('includeExperiments=1');
    const parsed = parseInsightsFailedTestsSearchParams(
      new URLSearchParams(url.split('?')[1])
    );
    expect(parsed?.includeExperiments).toBe(true);
  });

  it('builds tests URL with custom test run scope', () => {
    expect(
      buildInsightsFailedTestsUrl({
        endpointId: 'ep-1',
        runFilterMode: 'testRuns',
        timeRange: '1m',
        testRunIds: ['run-1', 'run-2'],
        includeExperiments: false,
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
