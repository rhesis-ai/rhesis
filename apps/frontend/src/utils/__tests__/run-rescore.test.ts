import { rescoreOf } from '@/utils/run-rescore';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';

const run = (fields: Record<string, unknown>) =>
  ({ id: 'run-1', ...fields }) as unknown as TestRunDetail;

describe('rescoreOf', () => {
  it('is null for a run that called its endpoint', () => {
    expect(rescoreOf(run({ run_config: {} }))).toBeNull();
  });

  it('names and links the run a re-score judged again', () => {
    expect(
      rescoreOf(
        run({
          run_config: { rescore: { source_run_id: 'run-0' } },
          rescore_source: { id: 'run-0', name: 'confident-donkey' },
        })
      )
    ).toEqual({
      label: 'Re-score of confident-donkey',
      what: 'confident-donkey',
      href: '/test-runs/run-0',
    });
  });

  it('still links a source run it has no name for', () => {
    expect(
      rescoreOf(
        run({
          run_config: { rescore: { source_run_id: 'run-0' } },
          rescore_source: { id: 'run-0', name: null },
        })
      )
    ).toMatchObject({
      label: 'Re-score of a test run',
      href: '/test-runs/run-0',
    });
  });

  it('says which production traces a window covered', () => {
    const origin = rescoreOf(
      run({
        run_config: {
          rescore: {
            window: {
              environment: 'production',
              from: '2026-12-01T09:00:00Z',
              to: '2026-12-08T09:00:00Z',
            },
          },
        },
      })
    );

    expect(origin?.href).toBeNull();
    expect(origin?.label).toMatch(
      /^Re-score of production traces, from .*2026.* to .*2026.*, in production$/
    );
  });

  it('counts chosen traces', () => {
    expect(
      rescoreOf(
        run({ run_config: { rescore: { window: { trace_ids: ['a', 'b'] } } } })
      )?.label
    ).toBe('Re-score of production traces, 2 chosen');
  });
});
