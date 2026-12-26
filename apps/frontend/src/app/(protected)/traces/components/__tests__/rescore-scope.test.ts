import { rescoreScope } from '../rescore-scope';

describe('rescoreScope', () => {
  it('takes the project alone when nothing is filtered', () => {
    const { request, note } = rescoreScope('p-1', { timeRange: 'all' }, {}, '');

    expect(request).toEqual({ project_id: 'p-1' });
    expect(note).toBe('Takes the newest traces matching this project.');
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
      'Takes the newest traces matching this project and the time range. ' +
        "It doesn't apply the search, evaluation status and agents filters."
    );
  });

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
    expect(note).toContain('Every stored trace in this project');
  });
});
