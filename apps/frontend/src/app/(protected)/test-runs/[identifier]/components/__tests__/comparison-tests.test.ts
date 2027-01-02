import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import {
  buildComparisonTests,
  countChanges,
  exampleOf,
} from '../comparison-tests';

jest.mock('@/utils/test-result-status', () => ({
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

const repeat = (testId: string, ...passes: (boolean | null)[]) =>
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
    expect(countChanges(tests)).toMatchObject({
      improved: 2,
      regressed: 0,
      unchanged: 1,
    });
    expect(tests[1].currentRuns).toEqual({ passed: 2, total: 3, other: 0 });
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
    expect(countChanges(tests)).toMatchObject({
      improved: 1,
      regressed: 0,
      unchanged: 0,
    });
  });
});

it('keeps every try of both sides, in the order they ran', () => {
  const late = { ...result('a', true), repeat_index: 1 };
  const early = { ...result('a', false), repeat_index: 0 };
  const [test] = buildComparisonTests([late, early], repeat('a', true));
  expect(test.currentResults.map(r => r.id)).toEqual([early.id, late.id]);
  expect(test.baselineResults).toHaveLength(1);
});

it('orders old tries, which have no number, by when they ran', () => {
  const late = { ...result('a', true), created_at: '2027-01-02' };
  const early = { ...result('a', true), created_at: '2027-01-01' };
  const [test] = buildComparisonTests([late, early], []);
  expect(test.currentResults.map(r => r.id)).toEqual([early.id, late.id]);
});

describe('results without a pass or fail', () => {
  it('leaves errors out of the counts, as the verdict does', () => {
    const [test] = buildComparisonTests(
      repeat('a', null, true, null),
      repeat('a', true, true, true)
    );
    expect(test.currentRuns).toEqual({ passed: 1, total: 1, other: 2 });
    expect(test.change).toBe('unchanged');
  });

  it('calls a test that only errored unclear, not failing', () => {
    const [test] = buildComparisonTests(repeat('a', null), repeat('a', true));
    expect(test.change).toBe('unclear');
  });
});

it('shows a failing result of a test that fails', () => {
  const current = repeat('a', true, false, false);
  const [test] = buildComparisonTests(current, repeat('a', true, true, true));
  expect(test.current.id).toBe(current[1].id);
});

describe('the order of the tests', () => {
  it('puts what got worse first, then what improved', () => {
    const tests = buildComparisonTests(
      [
        ...repeat('same', true),
        ...repeat('better', true),
        ...repeat('new', true),
        ...repeat('worse', false),
      ],
      [
        ...repeat('same', true),
        ...repeat('better', false),
        ...repeat('worse', true),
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
  it('shows the named try beside one the baseline passed', () => {
    const baseline = repeat('a', false, true, true);
    const current = repeat('a', true, false, false);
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
