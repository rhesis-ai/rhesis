import { getTestRunDisplayTimestamp, runTestsTagged } from '../test-run-utils';
import type { TestRunDetail } from '@/utils/api-client/interfaces/test-run';

describe('getTestRunDisplayTimestamp', () => {
  it('prefers attributes.started_at over created_at', () => {
    expect(
      getTestRunDisplayTimestamp({
        attributes: { started_at: '2024-06-01T10:00:00Z' },
        created_at: '2024-05-01T10:00:00Z',
        updated_at: '2024-07-01T10:00:00Z',
      })
    ).toBe('2024-06-01T10:00:00Z');
  });

  it('falls back to created_at then updated_at', () => {
    expect(
      getTestRunDisplayTimestamp({
        attributes: {},
        created_at: '2024-05-01T10:00:00Z',
        updated_at: '2024-07-01T10:00:00Z',
      })
    ).toBe('2024-05-01T10:00:00Z');

    expect(
      getTestRunDisplayTimestamp({
        attributes: {},
        created_at: '',
        updated_at: '2024-07-01T10:00:00Z',
      })
    ).toBe('2024-07-01T10:00:00Z');
  });
});

describe('runTestsTagged', () => {
  const run = (runConfig?: object) =>
    ({ id: 'run-1', run_config: runConfig }) as unknown as TestRunDetail;

  it('reads the tags from the run config, keeping only strings', () => {
    expect(runTestsTagged(run({ tests_tagged: ['billing', 3] }))).toEqual([
      'billing',
    ]);
  });

  it('is empty when the run ran every test', () => {
    expect(runTestsTagged(run({}))).toEqual([]);
    expect(runTestsTagged(run())).toEqual([]);
  });
});
