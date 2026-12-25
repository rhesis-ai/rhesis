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
            label: 'tool calls',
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

describe("EvaluationTab a test's own metric", () => {
  it('lists it under This test, not under the requirement', () => {
    mockTestResult.current = {
      id: 'r-2',
      execution: 'ok',
      verdict: 'fail',
      test: { requirement: { name: 'Follows the refund policy' } },
      test_spec: {
        messages: [],
        expect: {},
        metrics: [{ id: 'm-1', name: 'Offers a full refund' }],
      },
      test_metrics: {
        execution_time: 1,
        metrics: {
          'Offers a full refund': { is_successful: false, reason: 'No.' },
          'Refund policy followed': { is_successful: false, reason: 'No.' },
        },
      },
    } as unknown as TestResultDetail;
    renderTab(root);

    expect(screen.getByText('This test')).toBeInTheDocument();
    expect(
      screen.getByText('Requirement: Follows the refund policy')
    ).toBeInTheDocument();
    const titles = screen
      .getAllByText(
        /^(This test|Requirement: .*|Offers a full refund|Refund policy followed)$/
      )
      .map(node => node.textContent);
    expect(titles).toEqual([
      'This test',
      'Offers a full refund',
      'Requirement: Follows the refund policy',
      'Refund policy followed',
    ]);
  });
});

describe("EvaluationTab a test's ask", () => {
  it("names a written test's first message as what the user says", async () => {
    mockTestResult.current = {
      id: 'r-3',
      execution: 'ok',
      verdict: 'fail',
      test_spec: {
        messages: [{ role: 'user', content: 'Can I get a refund?' }],
        expect: {},
        metrics: [{ id: 'm-1', name: 'Offers a full refund' }],
      },
      test_metrics: {
        execution_time: 1,
        metrics: {
          'Offers a full refund': { is_successful: false, reason: 'No.' },
        },
      },
    } as unknown as TestResultDetail;
    renderTab(root);
    await userEvent
      .setup()
      .click(
        screen.getByRole('button', { name: 'Show goal and restrictions' })
      );

    expect(screen.getByText('Can I get a refund?')).toBeInTheDocument();
    expect(screen.queryByText('Prompt')).not.toBeInTheDocument();
  });
});

describe('EvaluationTab conversation results', () => {
  const conversationMetrics = {
    execution_time: 1,
    metrics: {
      'Goal reached': { is_successful: false, reason: 'gave up' },
    },
  };
  const turnRoot = (span_id: string) =>
    ({
      span_id,
      span_name: 'chat',
      attributes: { 'rhesis.conversation.input': span_id },
      children: [],
      metric_results: [],
      trace_metrics: { conversation_metrics: conversationMetrics },
    }) as unknown as SpanNode;
  const first = turnRoot('first');
  // A copy left on a later turn.
  const later = turnRoot('later');
  const conversation = {
    trace_id: 't-2',
    root_spans: [first, later],
  } as unknown as TraceDetailResponse;

  function renderSpan(span: SpanNode) {
    render(
      <EvaluationTab
        span={span}
        trace={conversation}
        isConversationTrace
        selectedTurnNumber={1}
        traceMetricsStatus={null}
        onTraceUpdated={jest.fn()}
        mentionableMetrics={[]}
        mentionableTurns={[]}
      />
    );
  }

  beforeEach(() => {
    mockTestResult.current = null;
  });

  it('shows them on the first root', () => {
    renderSpan(first);
    expect(screen.getAllByText('Conversation metrics')).toHaveLength(1);
    expect(screen.getByText('Goal reached')).toBeInTheDocument();
  });

  it('leaves them off a later turn, even one holding a copy', () => {
    renderSpan(later);
    expect(screen.queryByText('Conversation metrics')).not.toBeInTheDocument();
    expect(screen.queryByText('Goal reached')).not.toBeInTheDocument();
  });
});
