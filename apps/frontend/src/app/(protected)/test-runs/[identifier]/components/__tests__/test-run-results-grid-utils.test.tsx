import React from 'react';
import { render } from '@/test-utils';
import { axe } from 'jest-axe';
import GridBadge from '@/components/common/GridBadge';
import {
  getPromptContent,
  getTestResultDisplayStatus,
} from '../test-run-results-grid-utils';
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
      }),
      false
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
    const status = getTestResultDisplayStatus(
      {
        ...result({ 'Refund policy': { not_applicable: true } }),
        execution: 'error',
        verdict: null,
      } as TestResultDetail,
      false
    );

    expect(status.notApplicable).toBeUndefined();
    expect(status.label).not.toBe('Not applicable');
  });

  it('keeps the verdict when another metric applied', () => {
    const status = getTestResultDisplayStatus(
      result({
        'Refund policy': { not_applicable: true, is_successful: null },
        Politeness: { is_successful: true },
      }),
      false
    );

    expect(status.notApplicable).toBeUndefined();
    expect(status.passed).toBe(true);
  });
});

describe('getPromptContent', () => {
  const result = {
    prompt_id: 'asked',
    test: { id: 'test-1', prompt: { id: 'edited', content: 'New question' } },
  } as unknown as TestResultDetail;

  it('shows the question the result was asked', () => {
    const prompts = { asked: { content: 'Old question' } };
    expect(getPromptContent(result, prompts)).toBe('Old question');
  });

  it("falls back to the test's question when its prompt was replaced", () => {
    expect(getPromptContent(result, {})).toBe('New question');
  });
});
