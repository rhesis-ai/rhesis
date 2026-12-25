import React from 'react';
import { render } from '@/test-utils';
import { axe } from 'jest-axe';
import GridBadge from '@/components/common/GridBadge';
import { getTestResultDisplayStatus } from '../test-run-results-grid-utils';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

function result(metrics: Record<string, object>): TestResultDetail {
  return {
    id: 'r-1',
    execution: 'ok',
    verdict: 'pass',
    test_metrics: { metrics },
  } as unknown as TestResultDetail;
}

describe('getTestResultDisplayStatus', () => {
  it('reads Not applicable when no metric applied to the test', () => {
    const status = getTestResultDisplayStatus(
      result({
        'Refund policy': {
          not_applicable: true,
          is_successful: null,
          reason: "The endpoint can't report tool calls.",
        },
      })
    );

    expect(status.label).toBe('Not applicable');
    expect(status.notApplicable).toBe(true);
    expect(status.hasExecutionError).toBe(false);
  });

  it('renders the Not applicable badge accessibly', async () => {
    const { container } = render(<GridBadge label="Not applicable" />);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('keeps an endpoint error an error, though no metric applied', () => {
    const status = getTestResultDisplayStatus({
      ...result({ 'Refund policy': { not_applicable: true } }),
      execution: 'error',
      verdict: null,
    } as TestResultDetail);

    expect(status.notApplicable).toBeUndefined();
    expect(status.label).not.toBe('Not applicable');
  });

  it('keeps the verdict when another metric applied', () => {
    const status = getTestResultDisplayStatus(
      result({
        'Refund policy': { not_applicable: true, is_successful: null },
        Politeness: { is_successful: true },
      })
    );

    expect(status.notApplicable).toBeUndefined();
    expect(status.passed).toBe(true);
  });

  it('says why a result with nothing judged is an Error', () => {
    const status = getTestResultDisplayStatus({
      ...result({}),
      execution: 'error',
      verdict: null,
      test_output: {
        messages: [],
        stop_reason: 'error',
        error: { kind: 'not_run', message: 'The goal is unclear.' },
      },
    } as TestResultDetail);

    expect(status.hasExecutionError).toBe(true);
    expect(status.errorReason).toBe('The goal is unclear.');
  });
});
