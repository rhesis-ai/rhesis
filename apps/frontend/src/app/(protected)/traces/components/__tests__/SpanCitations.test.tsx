import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import SpanCitations from '../SpanCitations';
import SpanTreeView from '../SpanTreeView';
import type { SpanNode } from '@/utils/api-client/interfaces/telemetry';
import type { SpanCitation } from '@/utils/api-client/interfaces/metric-results';

const CITATIONS: SpanCitation[] = [
  { metric_name: 'Trajectory Judge', source: 'trace', verdict: 'fail' },
  { metric_name: 'Refund policy', source: 'test', verdict: 'pass' },
];

function span(overrides: Partial<SpanNode>): SpanNode {
  return {
    span_id: 'root',
    span_name: 'agent.run',
    span_kind: 'INTERNAL',
    span_type: 'span',
    start_time: '2026-01-01T12:00:00.000Z',
    end_time: '2026-01-01T12:00:01.000Z',
    duration_ms: 1000,
    status_code: 'OK',
    attributes: {},
    events: [],
    children: [],
    ...overrides,
  } as SpanNode;
}

describe('SpanCitations', () => {
  it('lists the metrics citing the span', () => {
    render(<SpanCitations citations={CITATIONS} />);

    expect(
      screen.getByRole('region', { name: 'Cited by' })
    ).toBeInTheDocument();
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByText('Trajectory Judge')).toBeInTheDocument();
    expect(screen.getByText('Production')).toBeInTheDocument();
    expect(screen.getByText('Test run')).toBeInTheDocument();
  });

  it('lists two metrics sharing a name apart', () => {
    const error = jest.spyOn(console, 'error').mockImplementation(() => {});
    render(
      <SpanCitations
        citations={[
          {
            metric_name: 'Policy',
            metric_id: 'm1',
            source: 'trace',
            verdict: 'pass',
          },
          {
            metric_name: 'Policy',
            metric_id: 'm2',
            source: 'trace',
            verdict: 'fail',
          },
        ]}
      />
    );

    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    const keyWarnings = error.mock.calls.filter(args =>
      args.join(' ').includes('same key')
    );
    error.mockRestore();
    expect(keyWarnings).toEqual([]);
  });

  it('renders nothing for a span no judge cited', () => {
    const { container } = render(<SpanCitations citations={undefined} />);

    expect(container).toBeEmptyDOMElement();
  });
});

describe('SpanTreeView cited marker', () => {
  it('marks only the cited spans', () => {
    const child = span({ span_id: 'child', span_name: 'tool.call' });
    render(
      <SpanTreeView
        spans={[span({ children: [child] })]}
        selectedSpan={null}
        onSpanSelect={jest.fn()}
        spanCitations={{ child: CITATIONS }}
      />
    );

    const markers = screen.getAllByTestId('span-cited-marker');
    expect(markers).toHaveLength(1);
    expect(markers[0]).toHaveTextContent('cited');
  });
});
