import { automatedMetricsPassed } from '../test-result-status';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

const withMetrics = (metrics: Record<string, unknown>) =>
  ({ test_metrics: { metrics } }) as unknown as TestResultDetail;

describe('automatedMetricsPassed', () => {
  it('is true when every metric passed and false when one failed', () => {
    expect(
      automatedMetricsPassed(
        withMetrics({ a: { is_successful: true }, b: { is_successful: true } })
      )
    ).toBe(true);
    expect(
      automatedMetricsPassed(
        withMetrics({ a: { is_successful: true }, b: { is_successful: false } })
      )
    ).toBe(false);
  });

  it('reads the automated verdict from before a human override', () => {
    expect(
      automatedMetricsPassed(
        withMetrics({
          a: { is_successful: true, override: { original_value: false } },
        })
      )
    ).toBe(false);
  });

  it('is unknown when there are no metrics or one has no verdict', () => {
    expect(automatedMetricsPassed(withMetrics({}))).toBeUndefined();
    expect(
      automatedMetricsPassed(
        withMetrics({ a: { is_successful: true }, b: { is_successful: null } })
      )
    ).toBeUndefined();
  });
});
