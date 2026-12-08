import type {
  BatchTotals,
  TestRunBatchRun,
} from '@/utils/api-client/interfaces/test-run-batch';
import {
  formatDelta,
  pairRuns,
  rateDelta,
  totalsRate,
} from '@/utils/test-run-batch-compare';

const totals = (passed: number, failed: number, errors = 0): BatchTotals => ({
  total_tests: passed + failed + errors,
  results: passed + failed + errors,
  passed,
  failed,
  errors,
  total_cost_usd: 0,
});

const run = (
  id: string,
  setId: string,
  t: BatchTotals,
  version: string | null = null
): TestRunBatchRun => ({
  id,
  name: id,
  status: 'Completed',
  test_set: { id: setId, name: `Set ${setId}` },
  experiment_id: null,
  version,
  started_at: null,
  completed_at: null,
  totals: t,
});

describe('totalsRate', () => {
  it('counts errors as failed', () => {
    expect(totalsRate(totals(3, 1, 4))).toBe(37.5);
    expect(totalsRate(totals(0, 0, 2))).toBe(0);
  });
  it('is null when nothing was judged', () => {
    expect(totalsRate(totals(0, 0))).toBeNull();
  });
});

describe('rateDelta and formatDelta', () => {
  it('is null when a side has no rate', () => {
    expect(rateDelta(50, null)).toBeNull();
    expect(rateDelta(null, 50)).toBeNull();
  });
  it('puts the sign in the text', () => {
    expect(formatDelta(12.345)).toBe('+12.3 pts');
    expect(formatDelta(-5)).toBe('-5.0 pts');
    expect(formatDelta(0.01)).toBe('No change');
  });
});

describe('pairRuns', () => {
  it('pairs by test set and version and computes the change', () => {
    const current = [
      run('a2', 'A', totals(9, 1)),
      run('b2', 'B', totals(1, 1), 'v2'),
      run('c2', 'C', totals(1, 0)),
    ];
    const baseline = [
      run('a1', 'A', totals(4, 1)),
      run('b1', 'B', totals(1, 0), 'v1'),
      run('b1b', 'B', totals(0, 1), 'v2'),
      run('d1', 'D', totals(1, 0)),
    ];
    const { rows, baselineOnly } = pairRuns(current, baseline);

    expect(rows.map(r => r.baseline?.id ?? null)).toEqual(['a1', 'b1b', null]);
    expect(rows[0].rate).toBe(90);
    expect(rows[0].baselineRate).toBe(80);
    expect(rows[0].delta).toBeCloseTo(10);
    expect(rows[1].delta).toBe(50);
    expect(rows[2].delta).toBeNull();
    expect(baselineOnly.map(r => r.id).sort()).toEqual(['b1', 'd1']);
  });

  it('pairs nothing without a baseline', () => {
    const { rows, baselineOnly } = pairRuns(
      [run('a', 'A', totals(1, 0))],
      null
    );
    expect(rows[0].baseline).toBeNull();
    expect(rows[0].delta).toBeNull();
    expect(baselineOnly).toEqual([]);
  });
});
