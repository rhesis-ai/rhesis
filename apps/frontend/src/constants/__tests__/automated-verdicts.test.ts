import { automatedStatusOf, automatedVerdicts } from '../outcomes';
import {
  automatedMetricsPassed,
  hasConflictingAnnotation,
  hasVerdict,
} from '@/utils/test-result-status';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

const skipped = { is_successful: null, not_applicable: true };
const skippedThenFailed = {
  is_successful: false,
  override: { original_value: null, original_not_applicable: true },
};
const undecidedThenPassed = {
  is_successful: true,
  override: { original_value: null },
};

function result(metrics: Record<string, object>, rest = {}): TestResultDetail {
  return { test_metrics: { metrics }, ...rest } as unknown as TestResultDetail;
}

describe('automatedVerdicts', () => {
  it('leaves out what had nothing to judge, also after a person judged it', () => {
    expect(
      automatedVerdicts({
        skipped,
        skippedThenFailed,
        a: { is_successful: true },
      })
    ).toEqual([true]);
  });

  it("never takes a person's verdict for the metric's own", () => {
    expect(automatedVerdicts({ undecidedThenPassed })).toEqual([null]);
  });
});

describe('a result with a metric that had nothing to judge', () => {
  it('passes when the other metrics passed', () => {
    expect(
      automatedMetricsPassed(result({ skipped, a: { is_successful: true } }))
    ).toBe(true);
    expect(automatedMetricsPassed(result({ skipped }))).toBeUndefined();
  });

  it("has no conflict with a person's verdict, and nothing to confirm", () => {
    const annotated = { last_annotation: {}, matches_annotation: false };
    expect(hasConflictingAnnotation(result({ skipped }, annotated))).toBe(
      false
    );
    expect(
      hasConflictingAnnotation(
        result({ a: { is_successful: true } }, annotated)
      )
    ).toBe(true);
    expect(
      hasVerdict(
        result({ skipped }, { execution: 'ok', verdict: 'inconclusive' })
      )
    ).toBe(false);
  });
});

describe('automatedStatusOf', () => {
  const crashed = { is_successful: false, error: 'rate limited' };

  it.each([
    [{ skipped }, null],
    [{ crashed }, 'Error'],
    [{ crashed, failed: { is_successful: false } }, 'Fail'],
    [{ undecidedThenPassed }, 'Inconclusive'],
    [{ skipped, passed: { is_successful: true } }, 'Pass'],
    [
      {
        judged: {
          is_successful: true,
          override: { original_value: null, original_error: 'rate limited' },
        },
      },
      'Error',
    ],
  ])('of %j is %s', (metrics, status) => {
    expect(automatedStatusOf(metrics as never)).toBe(status);
  });
});
