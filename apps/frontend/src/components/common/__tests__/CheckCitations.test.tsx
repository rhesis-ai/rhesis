import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import CheckCitations from '../CheckCitations';
import { metricChecks, withCitationTrace } from '@/utils/result-checks';
import type { MetricResult } from '@/utils/api-client/interfaces/test-results';

const TRACE = 't'.repeat(32);

function check(result: Partial<MetricResult>) {
  return metricChecks({
    'Trajectory Judge': {
      score: 0.9,
      reason: 'ok',
      backend: 'rhesis',
      description: '',
      is_successful: true,
      ...result,
    },
  })[0];
}

describe('citedSpans', () => {
  it('gathers the metric and unit citations, each span once', () => {
    const lookup = {
      index: 4,
      span_id: 'a',
      kind: 'tool.invoke',
      name: 'lookup_order',
    };
    const refund = {
      index: 5,
      span_id: 'b',
      kind: 'tool.invoke',
      name: 'issue_refund',
    };
    const unit = (spanId: string) => ({
      span_id: spanId,
      trace_id: TRACE,
      is_successful: true,
      relevant_spans: [lookup, refund],
    });
    const c = check({
      relevant_spans: [{ ...lookup, index: 1, name: 'support-api' }],
      spans: [unit('x'), unit('y')],
    });

    expect(c.cited?.map(s => [s.name, s.spanId, s.traceId])).toEqual([
      ['[1] support-api', 'a', undefined],
      ['[4] lookup_order', 'a', TRACE],
      ['[5] issue_refund', 'b', TRACE],
    ]);
  });

  it('keeps the same number in two traces apart', () => {
    const cited = (traceId: string) => ({
      span_id: 'x',
      trace_id: traceId,
      is_successful: true,
      relevant_spans: [{ index: 3, span_id: traceId, kind: 'tool.invoke' }],
    });
    const c = check({ spans: [cited('t1'), cited('t2')] });

    expect(c.cited?.map(s => s.traceId)).toEqual(['t1', 't2']);
  });

  it('is absent on older results', () => {
    expect(check({}).cited).toBeUndefined();
  });

  it("places a metric's own citations in the result's trace", () => {
    const c = check({
      relevant_spans: [{ index: 2, span_id: 'a', kind: 'tool.invoke' }],
    });

    const [placed] = withCitationTrace([{ checks: [c] }], TRACE);
    const [unplaced] = withCitationTrace([{ checks: [c] }], null);

    expect(placed.checks[0].cited?.[0].traceId).toBe(TRACE);
    expect(unplaced.checks[0].cited?.[0].traceId).toBeUndefined();
  });
});

describe('CheckCitations', () => {
  it('links each cited span and opens it', () => {
    const onOpenSpan = jest.fn();
    const [{ checks }] = withCitationTrace(
      [
        {
          checks: [
            check({
              relevant_spans: [
                {
                  index: 4,
                  span_id: 'a',
                  kind: 'tool.invoke',
                  name: 'lookup_order',
                },
                {
                  index: 5,
                  span_id: null,
                  kind: 'tool.invoke',
                  name: 'issue_refund',
                },
              ],
            }),
          ],
        },
      ],
      TRACE
    );

    render(<CheckCitations check={checks[0]} onOpenSpan={onOpenSpan} />);

    expect(screen.getByTestId('check-citations')).toHaveTextContent(
      'Based on[4] lookup_order,[5] issue_refund'
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'Open span [4] lookup_order' })
    );
    expect(onOpenSpan).toHaveBeenCalledWith(
      expect.objectContaining({ spanId: 'a', traceId: TRACE, cited: true })
    );
    // A reported tool call has no span to open.
    expect(
      screen.queryByRole('button', { name: 'Open span [5] issue_refund' })
    ).not.toBeInTheDocument();
  });

  it('shows plain text when the trace cannot be opened', () => {
    const c = check({
      relevant_spans: [{ index: 2, span_id: 'a', kind: 'tool.invoke' }],
    });

    render(<CheckCitations check={c} />);

    expect(screen.getByText('[2] tool.invoke')).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('shows plain text for a citation with no trace to open it in', () => {
    const c = check({
      relevant_spans: [{ index: 2, span_id: 'a', kind: 'tool.invoke' }],
    });

    render(<CheckCitations check={c} onOpenSpan={jest.fn()} />);

    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
