import React from 'react';
import { render, screen, within } from '@testing-library/react';
import SpanMetricResults, { spanUnitResults } from '../SpanMetricResults';
import type { StoredMetricResult } from '@/utils/api-client/interfaces/metric-results';

const row = (overrides: Partial<StoredMetricResult>): StoredMetricResult => ({
  id: 'r',
  source: 'trace',
  level: 'unit',
  metric_name: 'Refund Policy',
  not_applicable: false,
  has_override: false,
  occurred_at: '2026-11-30T10:00:00Z',
  verdict: 'pass',
  ...overrides,
});

describe('SpanMetricResults', () => {
  it("lists the units judged on the span, leaving the metric's own result to the sections above", () => {
    const rows = spanUnitResults([
      row({ id: 'unit' }),
      row({ id: 'combined', level: 'metric' }),
    ]);
    expect(rows.map(r => r.id)).toEqual(['unit']);
    expect(spanUnitResults(undefined)).toEqual([]);
  });

  it('shows verdict, source, score, measured value and reason', () => {
    render(
      <SpanMetricResults
        results={[
          row({
            id: 'a',
            verdict: 'fail',
            is_successful: false,
            source: 'test',
            score: 0.25,
            measured: 6.2,
            expected: 5,
            reason: 'Took longer than the limit.',
          }),
          row({ id: 'b', metric_name: 'Tone', is_successful: true }),
        ]}
      />
    );
    const section = screen.getByRole('region', { name: 'Judged on this span' });
    expect(within(section).getByText('1 of 2 passed')).toBeInTheDocument();
    expect(within(section).getByRole('img', { name: 'Failed' })).toBeVisible();
    expect(within(section).getByText('Test run')).toBeInTheDocument();
    expect(within(section).getByText('Production')).toBeInTheDocument();
    expect(
      within(section).getByText('Score 0.25 · Measured 6.20 · expected 5')
    ).toBeInTheDocument();
    expect(
      within(section).getByText('Took longer than the limit.')
    ).toBeInTheDocument();
  });

  it('lists not applicable results apart, with their reason', () => {
    render(
      <SpanMetricResults
        results={[
          row({ id: 'a', verdict: 'fail', is_successful: false }),
          row({
            id: 'b',
            metric_name: 'Latency',
            verdict: 'not_applicable',
            not_applicable: true,
            reason: 'The span has no timing.',
          }),
        ]}
      />
    );
    const heading = screen.getByRole('heading', { name: 'Not applicable' });
    const list = heading.nextElementSibling as HTMLElement;
    expect(within(list).getByText('Latency')).toBeInTheDocument();
    expect(
      within(list).getByText('The span has no timing.')
    ).toBeInTheDocument();
    // Not applicable is not counted as passed or failed.
    expect(screen.getByText('0 of 1 passed')).toBeInTheDocument();
  });

  it('renders nothing when no unit judged the span', () => {
    const { container } = render(<SpanMetricResults results={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
