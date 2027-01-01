import React from 'react';
import { render } from '@/test-utils';
import { axe } from 'jest-axe';
import GridBadge from '@/components/common/GridBadge';
import {
  annotationTitle,
  getExecutionErrorTooltip,
  getFailedMetricNames,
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
      {
        ...result({
          'Refund policy': {
            not_applicable: true,
            is_successful: null,
            reason: "The endpoint can't report tool calls.",
          },
        }),
        verdict: 'inconclusive',
      },
      false
    );

    expect(status.label).toBe('Not applicable');
    expect(status.hasExecutionError).toBe(false);
  });

  it('reads Inconclusive, and says why, when no metric was configured', () => {
    const test = {
      ...result({}),
      verdict: 'inconclusive',
      test: { requirement: { id: 'req-1', name: 'Refunds' } },
    } as unknown as TestResultDetail;
    const status = getTestResultDisplayStatus(test, false);

    expect(status.label).toBe('Inconclusive');
    expect(
      getExecutionErrorTooltip(test, status, [{ id: 'req-1', metrics: [] }])
    ).toContain('"Refunds" has no metrics configured');
  });

  it("shows a person's verdict on a test that ran without metrics", () => {
    const status = getTestResultDisplayStatus(
      {
        ...result({}),
        last_annotation: { status: { name: 'Pass' } },
      } as unknown as TestResultDetail,
      false
    );

    expect(status.label).toBe('Passed');
    expect(status.hasExecutionError).toBe(false);
  });

  it('sees no conflict when a person judges what no metric could', () => {
    const status = getTestResultDisplayStatus(
      {
        ...result({ 'Refund policy': { not_applicable: true } }),
        verdict: 'fail',
        last_annotation: { status: { name: 'Fail' } },
      } as unknown as TestResultDetail,
      false
    );

    expect(status.automatedStatus).toBeNull();
    expect(status.hasConflict).toBe(false);
    expect(status.passed).toBe(false);
  });

  it('keeps a metric a person judged out of the automated count', () => {
    const status = getTestResultDisplayStatus(
      result({
        'Refund policy': {
          is_successful: false,
          override: { original_value: null, original_not_applicable: true },
        },
        Politeness: { is_successful: true },
      }),
      false
    );

    expect(status.count).toBe('1/1');
    expect(status.passed).toBe(true);
  });

  it('reads a multi-turn row and the failed names as the metrics scored', () => {
    const judged = {
      ...result({
        Refund: {
          is_successful: false,
          override: { original_value: null, original_not_applicable: true },
        },
        Politeness: { is_successful: true },
      }),
      test_output: { goal_evaluation: {} },
      last_annotation: { status: { name: 'Pass' } },
    } as unknown as TestResultDetail;
    const status = getTestResultDisplayStatus(judged, true);

    expect(status.count).toBe('1/1');
    expect(status.automatedStatus).toBe('Pass');
    expect(getFailedMetricNames(judged)).toEqual([]);
  });

  it.each([
    [null, 'Inconclusive', 'Set to Pass by Sam'],
    [true, 'Pass', 'Confirmed by Sam'],
    [false, 'Fail', 'Changed to Pass by Sam'],
  ])('with an automated %s, says %s and "%s"', (own, automated, title) => {
    const judged = {
      ...result({
        Tone: { is_successful: true, override: { original_value: own } },
      }),
      last_annotation: { status: { name: 'Pass' }, user: { name: 'Sam' } },
    } as unknown as TestResultDetail;
    const status = getTestResultDisplayStatus(judged, false);

    expect(status.automatedStatus).toBe(automated);
    expect(
      status.annotationData && annotationTitle(status, status.annotationData)
    ).toBe(title);
    expect(getFailedMetricNames(judged)).toEqual(own === false ? ['Tone'] : []);
  });

  it('calls an undecided metric inconclusive, not failed, after a person passed it', () => {
    const status = getTestResultDisplayStatus(
      {
        ...result({
          Tone: { is_successful: true, override: { original_value: null } },
        }),
        last_annotation: { status: { name: 'Pass' } },
      } as unknown as TestResultDetail,
      false
    );

    expect(status.automatedStatus).toBe('Inconclusive');
    expect(status.hasConflict).toBe(false);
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
