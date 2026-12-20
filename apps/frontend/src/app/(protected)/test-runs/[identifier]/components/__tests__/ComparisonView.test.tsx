import { metricCounts } from '../ComparisonView';
import type { MetricResult } from '@/utils/api-client/interfaces/test-results';

const notApplicable = {
  score: null,
  is_successful: null,
  not_applicable: true,
  reason: 'The test has no expected response.',
} as unknown as MetricResult;

describe('metricCounts', () => {
  it('leaves not applicable metrics out of passed and total', () => {
    const counts = metricCounts({
      Relevance: { is_successful: true } as MetricResult,
      Tone: { is_successful: false } as MetricResult,
      'Exact Match': notApplicable,
    });

    expect(counts).toEqual({ passed: 1, total: 2 });
  });

  it('counts nothing when there are no metrics', () => {
    expect(metricCounts(undefined)).toEqual({ passed: 0, total: 0 });
  });
});
