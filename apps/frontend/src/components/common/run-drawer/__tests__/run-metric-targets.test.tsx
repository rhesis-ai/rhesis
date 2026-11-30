import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { UUID } from 'crypto';
import { MetricsField } from '../ScoringFields';
import { requestMetric } from '../run-drawer-format';
import { METRIC_MODE, type SelectedMetric } from '../run-drawer-types';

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

function renderField(
  metric: SelectedMetric,
  onTargetChange?: (id: UUID, target: string | undefined) => void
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

describe('a re-score target per metric', () => {
  it('offers only the targets the metric can take, in registry order', () => {
    renderField(RELEVANCE, jest.fn());

    fireEvent.mouseDown(
      screen.getByRole('combobox', { name: 'Target for Answer Relevancy' })
    );
    const options = within(screen.getByRole('listbox')).getAllByRole('option');

    expect(options.map(o => o.textContent)).toEqual([
      'Its own target (Each turn)',
      'The whole run',
      'Each retrieval',
    ]);
  });

  it('sends the chosen target, and none for its own', () => {
    const onTargetChange = jest.fn();
    renderField(RELEVANCE, onTargetChange);

    fireEvent.mouseDown(
      screen.getByRole('combobox', { name: 'Target for Answer Relevancy' })
    );
    fireEvent.click(screen.getByRole('option', { name: 'Each retrieval' }));
    expect(onTargetChange).toHaveBeenLastCalledWith('m-1', 'retrieval');
  });

  it('is only offered in a re-score', () => {
    renderField(RELEVANCE);

    expect(
      screen.queryByRole('combobox', { name: 'Target for Answer Relevancy' })
    ).toBeNull();
  });

  it('has no accessibility violations', async () => {
    const { container } = renderField(
      { ...RELEVANCE, target: 'retrieval' },
      jest.fn()
    );

    expect(await axe(container)).toHaveNoViolations();
  });
});

describe('requestMetric', () => {
  const chosen = { ...RELEVANCE, target: 'retrieval' };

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
