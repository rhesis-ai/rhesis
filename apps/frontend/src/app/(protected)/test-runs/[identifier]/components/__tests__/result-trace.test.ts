import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { traceOfResult } from '../result-trace';

function result(fields: Partial<TestResultDetail>): TestResultDetail {
  return { id: 'r-1', ...fields } as TestResultDetail;
}

describe('traceOfResult', () => {
  it('uses the result project for its own trace', () => {
    expect(
      traceOfResult(result({ trace_id: 't-1', project_id: 'p-run' }), 'p-x')
    ).toEqual({ traceId: 't-1', projectId: 'p-run' });
  });

  it('uses the trace project for a result scored from an existing trace', () => {
    const scored = result({
      trace_id: 't-2',
      project_id: 'p-run',
      test_output: {
        messages: [],
        stop_reason: 'script_ended',
        trace_id: 't-2',
        trace_project_id: 'p-prod',
      },
    });

    expect(traceOfResult(scored)).toEqual({
      traceId: 't-2',
      projectId: 'p-prod',
    });
  });

  it('falls back to the trace it was scored from', () => {
    const scored = result({
      project_id: 'p-run',
      test_output: {
        messages: [],
        stop_reason: 'script_ended',
        trace_id: 't-3',
        trace_project_id: 'p-prod',
      },
    });

    expect(traceOfResult(scored)).toEqual({
      traceId: 't-3',
      projectId: 'p-prod',
    });
  });

  it('has nothing to copy without a trace', () => {
    expect(traceOfResult(result({ project_id: 'p-run' }))).toBeNull();
  });
});
