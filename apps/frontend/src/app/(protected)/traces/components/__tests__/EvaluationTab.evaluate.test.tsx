import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import EvaluationTab from '../EvaluationTab';
import type {
  SpanNode,
  TraceDetailResponse,
} from '@/utils/api-client/interfaces/telemetry';

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('../useTraceTestResult', () => ({
  useTraceTestResult: () => ({
    testResult: null,
    loading: false,
    error: null,
    deleted: null,
  }),
}));

jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetText: () => ({ targetHints: {} }),
}));

jest.mock('../EvaluationVerdict', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('../TraceAnnotationsTab', () => ({
  __esModule: true,
  default: () => null,
}));

// The panel's own behaviour is tested apart; here only where it opens.
jest.mock('../EvaluateSpansPanel', () => ({
  __esModule: true,
  default: ({ id, onClose }: { id: string; onClose: () => void }) => (
    <section id={id} aria-label="Evaluate spans like this">
      <button type="button" onClick={onClose}>
        Close
      </button>
    </section>
  ),
}));

const unitRow = {
  id: 'u-1',
  source: 'test',
  level: 'unit',
  metric_name: 'Refund Policy',
  target: 'tool_call',
  unit_span_id: 'tool',
  span_name: 'issue_refund',
  is_successful: true,
  not_applicable: false,
  has_override: false,
  occurred_at: '',
  verdict: 'pass',
};

const judged = {
  id: 'db-tool',
  span_id: 'tool',
  span_name: 'ai.tool.invoke',
  attributes: {},
  children: [],
  metric_results: [unitRow],
} as unknown as SpanNode;

const unjudged = {
  ...judged,
  id: 'db-other',
  span_id: 'other',
  metric_results: [],
} as unknown as SpanNode;

const trace = (span: SpanNode) =>
  ({ trace_id: 't-1', root_spans: [span] }) as unknown as TraceDetailResponse;

function renderTab(span: SpanNode) {
  render(
    <EvaluationTab
      span={span}
      trace={trace(span)}
      isConversationTrace={false}
      selectedTurnNumber={null}
      traceMetricsStatus={null}
      onTraceUpdated={jest.fn()}
      mentionableMetrics={[]}
      mentionableTurns={[]}
    />
  );
}

describe('EvaluationTab: Evaluate spans like this', () => {
  it('sits beside the metrics on the span, and opens the panel in the tab', async () => {
    renderTab(judged);

    expect(screen.getByText('Metrics on this span (1)')).toBeInTheDocument();
    const button = screen.getByRole('button', {
      name: 'Evaluate spans like this',
    });
    expect(button).toHaveAttribute('aria-expanded', 'false');

    await userEvent.click(button);

    expect(button).toHaveAttribute('aria-expanded', 'true');
    const panel = screen.getByRole('region', {
      name: 'Evaluate spans like this',
    });
    expect(button).toHaveAttribute('aria-controls', panel.id);
  });

  it('is offered under the empty state too', () => {
    renderTab(unjudged);

    expect(
      screen.getByText('No checks were recorded for this span.')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Evaluate spans like this' })
    ).toBeInTheDocument();
  });

  it('gives focus back to the button when the panel closes', async () => {
    renderTab(judged);
    const button = screen.getByRole('button', {
      name: 'Evaluate spans like this',
    });
    await userEvent.click(button);

    await userEvent.click(screen.getByRole('button', { name: 'Close' }));

    expect(button).toHaveFocus();
    expect(button).toHaveAttribute('aria-expanded', 'false');
  });
});
