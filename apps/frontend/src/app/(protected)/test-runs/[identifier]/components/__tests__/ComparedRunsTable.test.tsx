import React from 'react';
import { render, screen } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import ComparedRunsTable, { type ComparedRun } from '../ComparedRunsTable';
import type { TraceMetricsResponse } from '@/utils/api-client/interfaces/telemetry';

function usage(
  overrides: Partial<TraceMetricsResponse> = {}
): TraceMetricsResponse {
  return {
    total_traces: 60,
    enriched_traces: 60,
    priced_traces: 60,
    total_spans: 180,
    total_tokens: 112557,
    total_input_tokens: 90000,
    total_output_tokens: 22557,
    total_cost_usd: 0.03,
    total_input_cost_usd: 0.02,
    total_output_cost_usd: 0.01,
    models_used: ['gemini-2.5-flash'],
    providers_used: ['gemini'],
    error_spans: 0,
    error_rate: 0,
    avg_duration_ms: 1,
    p50_duration_ms: 1,
    p95_duration_ms: 1,
    p99_duration_ms: 1,
    operation_breakdown: {},
    ...overrides,
  };
}

const show = (
  baseline: Partial<TraceMetricsResponse> | null,
  current: Partial<TraceMetricsResponse> | null,
  runs: { baseline?: Partial<ComparedRun>; current?: Partial<ComparedRun> } = {}
) =>
  render(
    <ComparedRunsTable
      baseline={{
        passRate: 97,
        usage: baseline && usage(baseline),
        ...runs.baseline,
      }}
      current={{
        passRate: 60,
        usage: current && usage(current),
        ...runs.current,
      }}
    />
  );

/** A row's current, baseline and change cells; undefined when it is left out. */
const row = (label: string) => {
  const header = screen.queryByRole('rowheader', { name: label });
  return (
    header &&
    Array.from(header.parentElement!.querySelectorAll('td')).map(
      cell => cell.textContent
    )
  );
};

describe('ComparedRunsTable', () => {
  it('puts the two runs side by side with the change', async () => {
    const { container } = show(
      { total_cost_usd: 0.05, total_tokens: 100000 },
      { total_cost_usd: 0.03, total_tokens: 112557 }
    );
    expect(
      screen.getAllByRole('columnheader').map(cell => cell.textContent)
    ).toEqual(['Figure', 'Current', 'Baseline', 'Change']);
    expect(row('Pass rate')).toEqual(['60%', '97%', '−37 points']);
    expect(row('Cost')).toEqual(['$0.03', '$0.05', '−$0.02']);
    expect(row('Tokens')).toEqual(['112,557', '100,000', '+12,557']);
    expect(row('Model')).toEqual([
      'gemini/gemini-2.5-flash',
      'gemini/gemini-2.5-flash',
      '',
    ]);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('colours less spending and a higher pass rate as better', () => {
    show({ total_cost_usd: 0.05 }, { total_cost_usd: 0.03 });
    expect(screen.getByText('−$0.02')).toHaveStyle({ color: '#38ad87' });
    expect(screen.getByText('−37 points')).not.toHaveStyle({
      color: '#38ad87',
    });
  });

  it('works out the pass rate change from the figures it shows', () => {
    show(null, null, {
      baseline: { passRate: 66.4 },
      current: { passRate: 67.5 },
    });
    expect(row('Pass rate')).toEqual(['68%', '66%', '+2 points']);
  });

  it('leaves out rows neither run has data for', () => {
    const nothing = {
      priced_traces: 0,
      total_cost_usd: 0,
      total_tokens: 0,
      models_used: [],
    };
    show(nothing, nothing);
    for (const label of ['Cost', 'Tokens', 'Model', 'Experiment', 'Started']) {
      expect(row(label)).toBeNull();
    }
  });

  it.each([
    ['before both numbers arrive', null],
    ['when neither run traced anything', { total_traces: 0 }],
  ])('shows no usage %s', (_, baseline) => {
    show(baseline, baseline);
    expect(row('Cost')).toBeNull();
    expect(row('Tokens')).toBeNull();
  });

  it('waits for the second run rather than showing half a comparison', () => {
    show(null, {});
    expect(row('Cost')).toBeNull();
  });

  it('never compares with a cost nobody computed, but still compares tokens', () => {
    show(
      { priced_traces: 0, total_cost_usd: 0, total_tokens: 112557 },
      { total_cost_usd: 0.05, total_tokens: 130000 }
    );
    expect(row('Cost')).toEqual(['$0.05', 'No cost data', '']);
    expect(row('Tokens')).toEqual(['130,000', '112,557', '+17,443']);
  });

  it('shows $0.00 for a run that was priced and free', () => {
    show({ total_cost_usd: 0 }, { total_cost_usd: 0 });
    expect(row('Cost')).toEqual(['$0.00', '$0.00', '']);
  });

  it('writes both costs and the change to the same decimals', () => {
    show({ total_cost_usd: 0.009834 }, { total_cost_usd: 0.010535 });
    expect(row('Cost')).toEqual(['$0.010535', '$0.009834', '+$0.000701']);
  });

  it('shows no change for floating-point noise', () => {
    show({ total_cost_usd: 0.3 }, { total_cost_usd: 0.1 * 3 });
    expect(row('Cost')).toEqual(['$0.30', '$0.30', '']);
  });

  it('still shows a change small enough to need six decimals', () => {
    show({ total_cost_usd: 0.000001 }, { total_cost_usd: 0.000003 });
    expect(row('Cost')?.[2]).toBe('+$0.000002');
  });
});
