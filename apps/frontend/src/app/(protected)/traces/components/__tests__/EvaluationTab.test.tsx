import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import EvaluationTab from '../EvaluationTab';
import type {
  SpanNode,
  TraceDetailResponse,
} from '@/utils/api-client/interfaces/telemetry';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';

const mockTestResult: { current: TestResultDetail | null } = { current: null };

jest.mock('../useTraceTestResult', () => ({
  useTraceTestResult: () => ({
    testResult: mockTestResult.current,
    loading: false,
    error: null,
    deleted: null,
  }),
}));

jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetText: () => ({
    unitLabels: { tool_call: 'tool calls' },
    targetHints: {},
  }),
}));

// Surfaces the status the tab works out.
jest.mock('../EvaluationVerdict', () => ({
  __esModule: true,
  default: ({ status }: { status: string | null }) => (
    <span data-testid="status">{status ?? 'Not evaluated'}</span>
  ),
}));

jest.mock('../TraceAnnotationsTab', () => ({
  __esModule: true,
  default: () => null,
}));

const unitRow = (unit_span_id: string, verdict: string) => ({
  id: `${unit_span_id}-${verdict}`,
  source: 'test',
  level: 'unit',
  metric_name: 'Refund Policy',
  target: 'tool_call',
  unit_span_id,
  span_name: 'issue_refund',
  is_successful: verdict === 'pass',
  not_applicable: false,
  has_override: false,
  occurred_at: '',
  verdict,
});

const tool = {
  span_id: 'tool',
  span_name: 'ai.tool.invoke',
  attributes: {},
  children: [],
  metric_results: [unitRow('tool', 'fail')],
} as unknown as SpanNode;

const root = {
  span_id: 'root',
  span_name: 'agent.run',
  attributes: {},
  children: [tool],
  metric_results: [],
} as unknown as SpanNode;

const trace = {
  trace_id: 't-1',
  root_spans: [root],
} as unknown as TraceDetailResponse;

function renderTab(span: SpanNode, onSpanSelect = jest.fn()) {
  render(
    <EvaluationTab
      span={span}
      trace={trace}
      isConversationTrace={false}
      selectedTurnNumber={null}
      traceMetricsStatus={null}
      onTraceUpdated={jest.fn()}
      mentionableMetrics={[]}
      mentionableTurns={[]}
      onSpanSelect={onSpanSelect}
    />
  );
  return onSpanSelect;
}

describe('EvaluationTab', () => {
  beforeEach(() => {
    mockTestResult.current = null;
  });

  it('gives a child span with only unit results the verdict its badge shows', () => {
    renderTab(tool);
    expect(screen.getByTestId('status')).toHaveTextContent('Fail');
    expect(screen.getByText('Judged on this span')).toBeInTheDocument();
    expect(
      screen.queryByText('No checks were recorded for this span.')
    ).not.toBeInTheDocument();
  });

  it('lists what judged the spans under a parent span, and selects one', async () => {
    const user = userEvent.setup();
    const onSpanSelect = renderTab(root);
    expect(screen.getByText('Judged under this span')).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: 'Select span issue_refund' })
    );
    expect(onSpanSelect).toHaveBeenCalledWith(tool);
  });

  it("selects a test unit's span in this trace from the test's checks", async () => {
    const user = userEvent.setup();
    mockTestResult.current = {
      id: 'r-1',
      execution: 'ok',
      verdict: 'fail',
      test_metrics: {
        execution_time: 1,
        metrics: {
          'Refund Policy': {
            is_successful: false,
            reason: '0 of 2 tool calls passed.',
            target: 'tool_call',
            matched: 2,
            passed: 0,
            spans: [
              {
                span_id: 'tool',
                trace_id: 't-1',
                name: 'issue_refund',
                is_successful: false,
              },
              {
                span_id: 'elsewhere',
                trace_id: 't-2',
                name: 'other_turn_call',
                is_successful: false,
              },
            ],
          },
        },
      },
    } as unknown as TestResultDetail;
    const onSpanSelect = renderTab(root);

    expect(
      screen.getByRole('button', { name: '0 of 2 tool calls passed' })
    ).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: 'Open span issue_refund' })
    );
    expect(onSpanSelect).toHaveBeenCalledWith(tool);
    // A unit in another trace can't be selected here, so it isn't a link.
    expect(
      screen.queryByRole('button', { name: 'Open span other_turn_call' })
    ).not.toBeInTheDocument();
    expect(screen.getByText('other_turn_call')).toBeInTheDocument();
  });
});
