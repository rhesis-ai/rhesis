import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import CheckCitations from '../CheckCitations';
import { metricChecks } from '@/utils/result-checks';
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
    const c = check({
      relevant_spans: [
        { index: 4, span_id: 'a', kind: 'tool.invoke', name: 'lookup_order' },
      ],
      spans: [
        {
          span_id: 'x',
          trace_id: TRACE,
          is_successful: true,
          relevant_spans: [
            {
              index: 4,
              span_id: 'a',
              kind: 'tool.invoke',
              name: 'lookup_order',
            },
            {
              index: 5,
              span_id: 'b',
              kind: 'tool.invoke',
              name: 'issue_refund',
            },
          ],
        },
      ],
    });

    expect(c.cited?.map(s => [s.name, s.spanId, s.traceId])).toEqual([
      ['[4] lookup_order', 'a', undefined],
      ['[5] issue_refund', 'b', TRACE],
    ]);
  });

  it('is absent on older results', () => {
    expect(check({}).cited).toBeUndefined();
  });
});

describe('CheckCitations', () => {
  it('links each cited span and opens it', () => {
    const onOpenSpan = jest.fn();
    const c = check({
      relevant_spans: [
        { index: 4, span_id: 'a', kind: 'tool.invoke', name: 'lookup_order' },
        { index: 5, span_id: null, kind: 'tool.invoke', name: 'issue_refund' },
      ],
    });

    render(<CheckCitations check={c} onOpenSpan={onOpenSpan} />);

    expect(screen.getByTestId('check-citations')).toHaveTextContent(
      'Based on[4] lookup_order,[5] issue_refund'
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'Open span [4] lookup_order' })
    );
    expect(onOpenSpan).toHaveBeenCalledWith(
      expect.objectContaining({ spanId: 'a', cited: true })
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
});
