import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import { resolveTurnCount } from '../run-meta';
import outputs from '../../../../../../../../../../tests/fixtures/test_outputs.json';

const OUTPUTS = outputs as unknown as Record<
  string,
  TestResultDetail['test_output']
>;

describe('resolveTurnCount', () => {
  it('counts the turns sent, leaving out given history', () => {
    expect(
      resolveTurnCount({
        test_output: OUTPUTS.given_history_output,
      } as TestResultDetail)
    ).toBe(1);
    expect(
      resolveTurnCount({
        test_output: OUTPUTS.simulated_output,
      } as TestResultDetail)
    ).toBe(3);
  });

  it('counts one turn for a result that sent none', () => {
    expect(
      resolveTurnCount({
        test_output: OUTPUTS.not_run_output,
      } as TestResultDetail)
    ).toBe(1);
    expect(resolveTurnCount({} as TestResultDetail)).toBe(1);
  });
});
