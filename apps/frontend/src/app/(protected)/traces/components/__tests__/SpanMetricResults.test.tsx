import React from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { axe } from 'jest-axe';
import SpanMetricResults, { spanResultGroups } from '../SpanMetricResults';
import type { StoredMetricResult } from '@/utils/api-client/interfaces/metric-results';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';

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

const node = (
  span_id: string,
  metric_results: StoredMetricResult[] = [],
  children: SpanNode[] = []
): SpanNode =>
  ({
    span_id,
    span_name: span_id,
    metric_results,
    children,
  }) as unknown as SpanNode;

describe('SpanMetricResults', () => {
  it("lists the span's units, leaving the metric's own result to the sections above", () => {
    const span = node('s', [
      row({ id: 'unit', unit_span_id: 's' }),
      row({ id: 'combined', level: 'metric' }),
    ]);
    const [group] = spanResultGroups(span);
    expect(group.results.map(r => r.id)).toEqual(['unit']);
    expect(spanResultGroups(node('empty'))).toEqual([]);
  });

  it('shows verdict, source, score, measured value and reason', () => {
    render(
      <SpanMetricResults
        span={node('s', [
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
        ])}
      />
    );
    const section = screen.getByRole('region', { name: 'Judged spans' });
    expect(
      within(section).getByRole('heading', { name: 'Judged on this span' })
    ).toBeInTheDocument();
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

  it("lists not applicable results apart, with their reason and the target's hint", () => {
    render(
      <SpanMetricResults
        targetHints={{ tool_call: 'Judges each tool call on its own.' }}
        span={node('s', [
          row({
            id: 'b',
            metric_name: 'Latency',
            target: 'tool_call',
            verdict: 'not_applicable',
            not_applicable: true,
            reason: 'The span has no timing.',
          }),
        ])}
      />
    );
    const heading = screen.getByRole('heading', { name: 'Not applicable' });
    const list = heading.nextElementSibling as HTMLElement;
    expect(within(list).getByText('Latency')).toBeInTheDocument();
    expect(
      within(list).getByText('The span has no timing.')
    ).toBeInTheDocument();
    expect(
      within(list).getByText('Target: Judges each tool call on its own.')
    ).toBeInTheDocument();
    // The meaning is visible text, not only the icon's hover title.
    expect(
      within(list).getByText('Not applicable: nothing to judge')
    ).toBeInTheDocument();
    // Not applicable is neither passed nor failed.
    expect(screen.getByText('None judged')).toBeInTheDocument();
  });

  it('lists the results of the spans under a parent agent span, by span', async () => {
    const user = userEvent.setup();
    const onSelectSpan = jest.fn();
    const refund = node('refund', [
      row({
        id: 'a',
        unit_span_id: 'refund',
        span_name: 'issue_refund',
        verdict: 'fail',
        is_successful: false,
      }),
    ]);
    const lookup = node('lookup', [
      row({ id: 'b', unit_span_id: 'lookup', span_name: 'lookup_order' }),
    ]);
    const agent = node('agent', [], [refund, node('plain', [], [lookup])]);

    render(<SpanMetricResults span={agent} onSelectSpan={onSelectSpan} />);

    expect(
      screen.getByRole('heading', { name: 'Judged under this span' })
    ).toBeInTheDocument();
    expect(screen.getByText('1 of 2 passed')).toBeInTheDocument();
    const headings = screen
      .getAllByRole('button', { name: /^Select span/ })
      .map(b => b.textContent);
    expect(headings).toEqual(['issue_refund', 'lookup_order']);
    await user.click(
      screen.getByRole('button', { name: 'Select span issue_refund' })
    );
    expect(onSelectSpan).toHaveBeenCalledWith(refund);
  });

  it('renders nothing when no unit judged the span or any under it', () => {
    const { container } = render(
      <SpanMetricResults span={node('s', [], [node('c')])} />
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('marks a review a re-score carried over, flagged when its judge disagrees', async () => {
    const { container } = render(
      <SpanMetricResults
        span={node('s', [
          row({
            id: 'a',
            unit_span_id: 's',
            is_successful: true,
            has_override: true,
            override: { original_value: false, carried_from: 'old-row' },
          }),
        ])}
      />
    );
    expect(
      screen.getByRole('img', { name: /This run's judge disagrees with it/ })
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('does not flag a carried review when the new judge reached no verdict', () => {
    render(
      <SpanMetricResults
        span={node('s', [
          row({
            id: 'a',
            unit_span_id: 's',
            is_successful: true,
            has_override: true,
            override: { original_value: null, carried_from: 'old-row' },
          }),
        ])}
      />
    );
    expect(
      screen.getByRole('img', {
        name: "A reviewer's verdict from an earlier run, carried over",
      })
    ).toBeInTheDocument();
  });

  it('has no axe violations', async () => {
    const { container } = render(
      <SpanMetricResults
        onSelectSpan={jest.fn()}
        span={node(
          'agent',
          [row({ id: 'a', unit_span_id: 'agent', verdict: 'inconclusive' })],
          [
            node('child', [
              row({
                id: 'b',
                unit_span_id: 'child',
                verdict: 'not_applicable',
                not_applicable: true,
              }),
            ]),
          ]
        )}
      />
    );
    expect(await axe(container)).toHaveNoViolations();
  });
});
