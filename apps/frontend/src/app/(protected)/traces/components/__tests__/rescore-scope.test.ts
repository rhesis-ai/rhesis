import { rescoreScope } from '../rescore-scope';

describe('rescoreScope', () => {
  it('takes the project alone when nothing is filtered', () => {
    const { request, note } = rescoreScope('p-1', { timeRange: 'all' }, {}, '');

    expect(request).toEqual({ project_id: 'p-1' });
    expect(note).toBe(
      'Takes the newest production traces matching this project.'
    );
  });

  it('takes the time range and names every filter it leaves out', () => {
    const { request, note } = rescoreScope(
      'p-1',
      {
        timeRange: 'custom',
        traceMetricsStatus: 'Fail',
        agents: ['billing_agent'],
      },
      {
        start_time_after: '2026-11-01T00:00:00Z',
        start_time_before: '2026-11-02T00:00:00Z',
      },
      'refund'
    );

    expect(request).toEqual({
      project_id: 'p-1',
      since: '2026-11-01T00:00:00Z',
      until: '2026-11-02T00:00:00Z',
    });
    expect(note).toBe(
      'Takes the newest production traces matching this project and the time range. ' +
        "It doesn't apply the search, evaluation status and agents filters."
    );
  });

  it('re-scores the test run the page is filtered by', () => {
    const { request, note } = rescoreScope(
      'p-1',
      { timeRange: 'all', environment: 'production', testRunId: 'run-3' },
      {},
      ''
    );

    expect(request).toEqual({ project_id: 'p-1', test_run_id: 'run-3' });
    expect(note).toBe(
      'Re-scores the test run: a new run judges its results again.'
    );
  });

  it.each(['selected', 'everything'] as const)(
    'keeps to the test run when the scope is %s',
    kind => {
      const { request } = rescoreScope(
        'p-1',
        { timeRange: 'all', testRunId: 'run-3' },
        {},
        '',
        kind,
        ['t-1']
      );

      expect(request).toEqual({ project_id: 'p-1', test_run_id: 'run-3' });
    }
  );

  it('takes only the ticked traces, filters and all ignored', () => {
    const { request, note } = rescoreScope(
      'p-1',
      { timeRange: '7d', environment: 'production' },
      { start_time_after: '2026-11-01T00:00:00Z' },
      'refund',
      'selected',
      ['t-1', 't-2']
    );

    expect(request).toEqual({ project_id: 'p-1', trace_ids: ['t-1', 't-2'] });
    expect(note).toContain('ticked in the list');
  });

  it('takes the whole project when nothing is to be filtered', () => {
    const { request, note } = rescoreScope(
      'p-1',
      { timeRange: '7d', environment: 'production' },
      { start_time_after: '2026-11-01T00:00:00Z' },
      'refund',
      'everything'
    );

    expect(request).toEqual({ project_id: 'p-1' });
    expect(note).toContain('The production traces of this project');
  });
});
