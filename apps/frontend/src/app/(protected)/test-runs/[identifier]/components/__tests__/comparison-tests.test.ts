import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  buildComparisonTests,
  countChanges,
  exampleOf,
  unequalTrials,
} from '../comparison-tests';

jest.mock('@/utils/test-result-status', () => ({
  ...jest.requireActual('@/utils/test-result-status'),
  getEffectiveTestResultStatus: (result: { passed: boolean | null }) =>
    result.passed === null ? 'Error' : result.passed ? 'Pass' : 'Fail',
}));

let next = 0;
const result = (testId: string, passed: boolean | null) =>
  ({
    id: `r-${(next += 1)}`,
    test_id: testId,
    prompt_id: `p-${testId}`,
    passed,
  }) as unknown as TestResultDetail;

const trial = (testId: string, ...passes: (boolean | null)[]) =>
  passes.map(p => result(testId, p));

describe('buildComparisonTests', () => {
  it('counts tests, not results, when the current run trials them', () => {
    // 3 tests played once in the baseline, three times now: the case that read "Improved (23)".
    const baseline = [
      ...trial('a', false),
      ...trial('b', false),
      ...trial('c', true),
    ];
    const current = [
      ...trial('a', true, true, true),
      ...trial('b', true, false, true),
      ...trial('c', true, true, true),
    ];

    const tests = buildComparisonTests(current, baseline);

    expect(tests).toHaveLength(3);
    expect(countChanges(tests)).toMatchObject({
      improved: 1,
      regressed: 0,
      unchanged: 2,
    });
    expect(tests[1].currentRuns).toEqual({ passed: 2, total: 3, other: 0 });
    // One failed trial fails the test, so its failed trial shows how it went.
    expect(tests[1].current.id).toBe(current[4].id);
  });

  it('does not call a test that failed before and after a regression', () => {
    const tests = buildComparisonTests(
      trial('a', true, false, false),
      trial('a', true, true, false)
    );

    expect(tests[0].change).toBe('unchanged');
  });

  it('calls a test improved once its last failing trial passes', () => {
    const tests = buildComparisonTests(
      trial('a', true, true, true),
      trial('a', true, true, false)
    );

    expect(tests[0].change).toBe('improved');
  });

  it('leaves a test the baseline never played out of the counts', () => {
    const tests = buildComparisonTests(
      [...trial('a', true), ...trial('new', true)],
      trial('a', false)
    );

    expect(tests[1].baseline).toBeUndefined();
    expect(tests[1].change).toBeUndefined();
    expect(countChanges(tests)).toMatchObject({
      improved: 1,
      regressed: 0,
      unchanged: 0,
    });
  });
});

it('keeps every trial of both sides, in the order they ran', () => {
  const late = { ...result('a', true), trial_index: 1 };
  const early = { ...result('a', false), trial_index: 0 };
  const [test] = buildComparisonTests([late, early], trial('a', true));
  expect(test.currentResults.map(r => r.id)).toEqual([early.id, late.id]);
  expect(test.baselineResults).toHaveLength(1);
});

it('orders old trials, which have no number, by when they ran', () => {
  const late = { ...result('a', true), created_at: '2027-01-02' };
  const early = { ...result('a', true), created_at: '2027-01-01' };
  const [test] = buildComparisonTests([late, early], []);
  expect(test.currentResults.map(r => r.id)).toEqual([early.id, late.id]);
});

describe('results without a pass or fail', () => {
  it('leaves errors out of the counts, as the verdict does', () => {
    const [test] = buildComparisonTests(
      trial('a', null, true, null),
      trial('a', true, true, true)
    );
    expect(test.currentRuns).toEqual({ passed: 1, total: 1, other: 2 });
    expect(test.change).toBe('unchanged');
  });

  it('calls a test that only errored unclear, not failing', () => {
    const [test] = buildComparisonTests(trial('a', null), trial('a', true));
    expect(test.change).toBe('unclear');
  });
});

it('shows a failing result of a test that fails', () => {
  const current = trial('a', true, false, false);
  const [test] = buildComparisonTests(current, trial('a', true, true, true));
  expect(test.current.id).toBe(current[1].id);
});

describe('the order of the tests', () => {
  it('puts what got worse first, then what improved', () => {
    const tests = buildComparisonTests(
      [
        ...trial('same', true),
        ...trial('better', true),
        ...trial('new', true),
        ...trial('worse', false),
      ],
      [
        ...trial('same', true),
        ...trial('better', false),
        ...trial('worse', true),
      ]
    );
    expect(tests.map(t => t.current.test_id)).toEqual([
      'worse',
      'better',
      'same',
      'new',
    ]);
  });
});

describe('exampleOf', () => {
  it('shows the named trial beside one the baseline passed', () => {
    const baseline = trial('a', false, true, true);
    const current = trial('a', true, false, false);
    const tests = buildComparisonTests(current, baseline);

    const example = exampleOf(current[1].id, tests);

    expect(example?.current.id).toBe(current[1].id);
    expect(example?.baseline?.id).toBe(baseline[1].id);
    expect(example?.id).toBe(tests[0].id);
  });

  it('is nothing for a result that is not in the run', () => {
    expect(exampleOf('gone', [])).toBeUndefined();
  });
});

describe('unequalTrials', () => {
  it('tells how often each run played its tests when that differs', () => {
    const tests = buildComparisonTests(
      trial('a', true, true, true),
      trial('a', true)
    );
    expect(unequalTrials(tests)).toEqual({ baseline: 1, current: 3 });
  });

  it('is silent when both played alike, or a test is new', () => {
    const tests = buildComparisonTests(
      [...trial('a', true), ...trial('new', true, true)],
      trial('a', true)
    );
    expect(unequalTrials(tests)).toBeNull();
  });

  it('counts a result that was written again once, as its newest', () => {
    const old = { ...result('a', false), trial_index: 0 };
    const newest = {
      ...trial('a', true)[0],
      id: 'again',
      trial_index: 0,
      created_at: '2099-01-01',
    } as unknown as TestResultDetail;
    const tests = buildComparisonTests([old, newest], trial('a', true));
    expect(unequalTrials(tests)).toBeNull();
    expect(tests[0]).toMatchObject({
      change: 'unchanged',
      currentRuns: { passed: 1, total: 1 },
    });
  });
});
