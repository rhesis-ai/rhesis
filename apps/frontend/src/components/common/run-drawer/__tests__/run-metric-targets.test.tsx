import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { UUID } from 'crypto';
import { MetricsField } from '../ScoringFields';
import { requestMetric, unjudgeableNotes } from '../run-drawer-format';
import type { EndpointReport } from '@/utils/api-client/interfaces/endpoint';
import { METRIC_MODE, type SelectedMetric } from '../run-drawer-types';
import type { MetricTarget } from '@/utils/api-client/interfaces/metric';

const mockMetricDetail = jest.fn();

jest.mock('@/hooks/useLookups', () => ({
  useMetricTargets: () => ({
    data: [
      { on: 'turn', label: 'Each turn', per_span: false },
      { on: 'conversation', label: 'The conversation', per_span: false },
      { on: 'run', label: 'The whole run', per_span: false },
      { on: 'retrieval', label: 'Each retrieval', per_span: true },
      { on: 'tool_call', label: 'Each tool call', per_span: true },
    ],
  }),
}));

jest.mock('@/hooks/useMetricDetail', () => ({
  useMetricDetail: (id: string, enabled: boolean) =>
    mockMetricDetail(id, enabled),
}));

jest.mock('@/components/common/SelectMetricsDialog', () => ({
  __esModule: true,
  default: () => null,
}));

const RELEVANCE: SelectedMetric = {
  id: 'm-1' as UUID,
  name: 'Answer Relevancy',
  supportedTargets: ['turn', 'retrieval', 'run'],
  savedTarget: 'turn',
};

const REFUNDS: MetricTarget = { on: 'tool_call', name: 'issue_refund' };

function renderField(
  metric: SelectedMetric,
  onTargetChange?: (id: UUID, target: MetricTarget | undefined) => void
) {
  return render(
    <MetricsField
      metricMode={METRIC_MODE.CUSTOM}
      onMetricModeChange={jest.fn()}
      testSetMetricCount={0}
      selectedMetrics={[metric]}
      onAddMetric={jest.fn()}
      onRemoveMetric={jest.fn()}
      onTargetChange={onTargetChange}
    />
  );
}

function options() {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: /^Target for / }));
  return within(screen.getByRole('listbox'))
    .getAllByRole('option')
    .map(o => o.textContent);
}

beforeEach(() => {
  mockMetricDetail.mockReset();
  mockMetricDetail.mockReturnValue({ data: undefined });
});

describe('a re-score target per metric', () => {
  it('offers only the targets the metric can take, in registry order', () => {
    renderField(RELEVANCE, jest.fn());

    expect(options()).toEqual([
      'Its own target (Each turn)',
      'The whole run',
      'Each retrieval',
    ]);
  });

  it('sends the chosen target, and none for its own', () => {
    const onTargetChange = jest.fn();
    renderField(RELEVANCE, onTargetChange);

    options();
    fireEvent.click(screen.getByRole('option', { name: 'Each retrieval' }));
    expect(onTargetChange).toHaveBeenLastCalledWith('m-1', { on: 'retrieval' });
  });

  it('is only offered in a re-score', () => {
    renderField(RELEVANCE);

    expect(
      screen.queryByRole('combobox', { name: 'Target for Answer Relevancy' })
    ).toBeNull();
  });

  it('has no accessibility violations', async () => {
    const { container } = renderField(
      { ...RELEVANCE, target: { on: 'retrieval' } },
      jest.fn()
    );

    expect(await axe(container)).toHaveNoViolations();
  });
});

describe('a re-run of a run with a named target', () => {
  // A re-run knows only what the earlier run stored: the id, name and target.
  const carried: SelectedMetric = {
    id: 'm-2' as UUID,
    name: 'Refund Policy',
    target: REFUNDS,
  };

  it('reads what the metric can take and shows the whole target', () => {
    mockMetricDetail.mockReturnValue({
      data: {
        supported_targets: ['turn', 'tool_call'],
        config: { target: { on: 'turn' } },
      },
    });
    renderField(carried, jest.fn());

    expect(mockMetricDetail).toHaveBeenCalledWith('m-2', true);
    expect(
      screen.getByRole('combobox', { name: 'Target for Refund Policy' })
    ).toHaveTextContent('Each tool call (issue_refund)');
    expect(options()).toEqual([
      'Its own target (Each turn)',
      'Each tool call (issue_refund)',
    ]);
  });

  it('can go back to the metric own target', () => {
    mockMetricDetail.mockReturnValue({
      data: { supported_targets: ['turn', 'tool_call'], config: {} },
    });
    const onTargetChange = jest.fn();
    renderField(carried, onTargetChange);

    options();
    fireEvent.click(screen.getByRole('option', { name: 'Its own target' }));

    expect(onTargetChange).toHaveBeenLastCalledWith('m-2', undefined);
  });

  it('sends the whole target', () => {
    expect(requestMetric(carried, true)).toEqual({
      id: 'm-2',
      name: 'Refund Policy',
      target: REFUNDS,
    });
  });

  it('a metric picked in the drawer needs no lookup', () => {
    renderField(RELEVANCE, jest.fn());

    expect(mockMetricDetail).toHaveBeenCalledWith('m-1', false);
  });
});

describe('requestMetric', () => {
  const chosen = { ...RELEVANCE, target: { on: 'retrieval' } };

  it('sends the run target in a re-score', () => {
    expect(requestMetric(chosen, true)).toEqual({
      id: 'm-1',
      name: 'Answer Relevancy',
      target: { on: 'retrieval' },
    });
  });

  it('leaves it out of a run that calls the endpoint', () => {
    expect(requestMetric(chosen, false)).toEqual({
      id: 'm-1',
      name: 'Answer Relevancy',
    });
  });
});

describe('metrics the endpoint cannot judge', () => {
  const report = {
    targets: [
      {
        on: 'tool_call',
        availability: 'not_possible',
        traces: 0,
        hint: 'Map tool_calls in the response mapping, or turn on tracing.',
      },
      { on: 'turn', availability: 'seen', traces: 4 },
    ],
  } as unknown as EndpointReport;
  const refundPolicy: SelectedMetric = {
    id: 'm-2' as UUID,
    name: 'Refund policy',
    savedTarget: 'tool_call',
  };

  it('names the metric, the endpoint and the fix', () => {
    expect(
      unjudgeableNotes([RELEVANCE, refundPolicy], report, 'Support REST')
    ).toEqual({
      'm-2':
        "Refund policy can't be judged on Support REST. Map tool_calls in the response mapping, or turn on tracing.",
    });
  });

  it('reads a run target over the saved one', () => {
    const asTurn = { ...refundPolicy, target: { on: 'turn' } as MetricTarget };
    expect(unjudgeableNotes([asTurn], report, 'Support REST')).toEqual({});
  });

  it('says it under the metric', async () => {
    const { container } = render(
      <MetricsField
        metricMode={METRIC_MODE.CUSTOM}
        onMetricModeChange={jest.fn()}
        testSetMetricCount={0}
        selectedMetrics={[refundPolicy]}
        onAddMetric={jest.fn()}
        onRemoveMetric={jest.fn()}
        unjudgeable={{
          'm-2': "Refund policy can't be judged on Support REST.",
        }}
      />
    );
    expect(
      screen.getByText("Refund policy can't be judged on Support REST.")
    ).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it.each([METRIC_MODE.TEST_SET, METRIC_MODE.REQUIREMENT])(
    'says it for %s metrics too',
    async mode => {
      const { container } = render(
        <MetricsField
          metricMode={mode}
          onMetricModeChange={jest.fn()}
          testSetMetricCount={1}
          selectedMetrics={[]}
          onAddMetric={jest.fn()}
          onRemoveMetric={jest.fn()}
          unjudgeable={{
            'm-2': "Refund policy can't be judged on Support REST.",
          }}
        />
      );
      expect(screen.getByTestId('run-metric-warnings')).toHaveTextContent(
        "Refund policy can't be judged on Support REST."
      );
      expect(await axe(container)).toHaveNoViolations();
    }
  );
});
