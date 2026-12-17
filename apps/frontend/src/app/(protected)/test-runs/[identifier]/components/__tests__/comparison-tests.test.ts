import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  buildComparisonTests,
  countChanges,
  runsLabel,
} from '../comparison-tests';

jest.mock('@/utils/test-result-status', () => ({
  getEffectiveTestResultStatus: (result: { passed: boolean }) =>
    result.passed ? 'Pass' : 'Fail',
}));

let next = 0;
const result = (testId: string, passed: boolean) =>
  ({
    id: `r-${(next += 1)}`,
    test_id: testId,
    prompt_id: `p-${testId}`,
    passed,
  }) as unknown as TestResultDetail;

const repeat = (testId: string, ...passes: boolean[]) =>
  passes.map(p => result(testId, p));

describe('buildComparisonTests', () => {
  it('counts tests, not results, when the current run repeats them', () => {
    // 3 tests played once in the baseline, three times now: the case that read "Improved (23)".
    const baseline = [
      ...repeat('a', false),
      ...repeat('b', false),
      ...repeat('c', true),
    ];
    const current = [
      ...repeat('a', true, true, true),
      ...repeat('b', true, false, true),
      ...repeat('c', true, true, true),
    ];

    const tests = buildComparisonTests(current, baseline);

    expect(tests).toHaveLength(3);
    expect(countChanges(tests)).toEqual({
      improved: 2,
      regressed: 0,
      unchanged: 1,
    });
    expect(tests[1].currentRuns).toEqual({ passed: 2, total: 3 });
    expect(tests[1].current.id).toBe(current[3].id);
  });

  it('calls a lower pass fraction a regression', () => {
    const tests = buildComparisonTests(
      repeat('a', true, false, false),
      repeat('a', true, true, false)
    );

    expect(tests[0].change).toBe('regressed');
  });

  it('counts a test that passed most runs before and after as unchanged, as the verdict does', () => {
    const tests = buildComparisonTests(
      repeat('a', true, true, true),
      repeat('a', true, true, false)
    );

    expect(tests[0].change).toBe('unchanged');
  });

  it('leaves a test the baseline never played out of the counts', () => {
    const tests = buildComparisonTests(
      [...repeat('a', true), ...repeat('new', true)],
      repeat('a', false)
    );

    expect(tests[1].baseline).toBeUndefined();
    expect(tests[1].change).toBeUndefined();
    expect(countChanges(tests)).toEqual({
      improved: 1,
      regressed: 0,
      unchanged: 0,
    });
  });
});

describe('runsLabel', () => {
  it('names the runs only for a repeated test', () => {
    expect(runsLabel({ passed: 2, total: 3 })).toBe('2 of 3 runs passed');
    expect(runsLabel({ passed: 1, total: 1 })).toBeNull();
    expect(runsLabel(undefined)).toBeNull();
  });
});
