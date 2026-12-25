import { renderHook } from '@testing-library/react';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { useTestResultAnnotationTargets } from '../useAnnotationTargets';
import outputs from '../../../../../../tests/fixtures/test_outputs.json';

const OUTPUTS = outputs as unknown as Record<
  string,
  TestResultDetail['test_output']
>;

describe('useTestResultAnnotationTargets', () => {
  it('offers only sent replies, numbered from 1', () => {
    const result = {
      test_metrics: { execution_time: 1, metrics: { Tone: {} } },
      test_output: OUTPUTS.given_history_output,
    } as unknown as TestResultDetail;

    const { result: targets } = renderHook(() =>
      useTestResultAnnotationTargets(result, result)
    );

    expect(targets.current.turns.map(t => t.display)).toEqual(['Reply 3']);
    expect(targets.current.metrics.map(m => m.display)).toEqual(['Tone']);
  });

  it('offers no replies without the conversation', () => {
    const { result: targets } = renderHook(() =>
      useTestResultAnnotationTargets(null, null)
    );
    expect(targets.current.turns).toEqual([]);
  });
});
