import React from 'react';
import { render, screen, fireEvent, waitFor } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import type { Project } from '@/utils/api-client/interfaces/project';
import TraceMetricsRules from '../TraceMetricsRules';
import { useTraceMetricsSave } from '../useTraceMetricsSave';

/** The rules as ProjectTraceMetrics renders them, sharing its save. */
function Rules({
  project: shown,
  onProjectUpdate,
  disabled,
}: {
  project: Project;
  onProjectUpdate: (update: Partial<Project>) => Promise<boolean>;
  disabled?: boolean;
}) {
  const save = useTraceMetricsSave(shown, onProjectUpdate);
  return <TraceMetricsRules project={shown} save={save} disabled={disabled} />;
}

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetOptions: () => ({
    data: {
      targets: [],
      readers: [],
      special_fields: [{ field: 'kind', label: 'Kind' }],
      operators: [
        { op: '==', takes_value: true, value_type: 'text' },
        { op: 'exists', takes_value: false, value_type: 'none' },
      ],
    },
  }),
}));

jest.mock('@/hooks/useMetricTargetBuilder', () => ({
  useSpanAttributeCatalogue: () => ({ data: undefined }),
}));

const FILTER = [{ field: 'kind', op: '==', value: 'llm' }];

const project = (traceMetrics: unknown) =>
  ({
    id: 'project-1',
    name: 'P',
    attributes: { trace_metrics: traceMetrics, other: 1 },
  }) as unknown as Project;

describe('TraceMetricsRules', () => {
  it('saves the sampling rate in the dict form, keeping the metric ids', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);
    const { container } = render(
      <Rules project={project(['m-1'])} onProjectUpdate={onProjectUpdate} />
    );
    expect(await axe(container)).toHaveNoViolations();
    expect(screen.getByText(/Test runs are never scored here/)).toBeVisible();

    const field = screen.getByLabelText('Score this share of traces');
    expect(field).toHaveValue(100);
    fireEvent.change(field, { target: { value: '20' } });
    fireEvent.blur(field);

    await waitFor(() =>
      expect(onProjectUpdate).toHaveBeenCalledWith({
        attributes: {
          other: 1,
          trace_metrics: { metric_ids: ['m-1'], sampling_rate: 0.2 },
        },
      })
    );
  });

  it('shows the stored filter and saves it without a removed condition', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);
    render(
      <Rules
        project={project({
          enabled: true,
          metric_ids: ['m-1'],
          filter: FILTER,
        })}
        onProjectUpdate={onProjectUpdate}
      />
    );

    expect(screen.getByRole('group', { name: 'Condition 1' })).toBeVisible();
    await userEvent.click(
      screen.getByRole('button', { name: 'Remove condition 1' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save filter' }));

    await waitFor(() =>
      expect(onProjectUpdate).toHaveBeenCalledWith({
        attributes: {
          other: 1,
          trace_metrics: { enabled: true, metric_ids: ['m-1'] },
        },
      })
    );
  });

  it('keeps a sampling change made just before saving the filter', async () => {
    const onProjectUpdate = jest.fn().mockResolvedValue(true);
    render(
      <Rules project={project(['m-1'])} onProjectUpdate={onProjectUpdate} />
    );
    await userEvent.click(
      screen.getByRole('button', { name: 'Add condition' })
    );
    await userEvent.click(
      screen.getByRole('button', { name: 'Remove condition 1' })
    );

    const field = screen.getByLabelText('Score this share of traces');
    await userEvent.clear(field);
    await userEvent.type(field, '20');
    // Leaving the field saves the rate as the filter's save starts.
    await userEvent.click(screen.getByRole('button', { name: 'Save filter' }));

    await waitFor(() => expect(onProjectUpdate).toHaveBeenCalledTimes(2));
    expect(onProjectUpdate).toHaveBeenLastCalledWith({
      attributes: {
        other: 1,
        trace_metrics: { metric_ids: ['m-1'], sampling_rate: 0.2 },
      },
    });
  });

  it('takes whole percents only', () => {
    render(<Rules project={project(['m-1'])} onProjectUpdate={jest.fn()} />);

    const field = screen.getByLabelText('Score this share of traces');
    fireEvent.change(field, { target: { value: '0.4' } });

    expect(
      screen.getByText('A whole number from 0 to 100.')
    ).toBeInTheDocument();
  });

  it('refuses to save an incomplete condition', async () => {
    const onProjectUpdate = jest.fn();
    render(
      <Rules project={project(['m-1'])} onProjectUpdate={onProjectUpdate} />
    );

    await userEvent.click(
      screen.getByRole('button', { name: 'Add condition' })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Save filter' }));

    expect(screen.getByRole('alert')).toHaveTextContent(
      'Complete or remove the marked conditions.'
    );
    expect(onProjectUpdate).not.toHaveBeenCalled();
  });

  it('shows the rules read-only without the right to change the project', () => {
    render(
      <Rules
        project={project({ metric_ids: [], filter: FILTER })}
        onProjectUpdate={jest.fn()}
        disabled
      />
    );

    expect(screen.getByLabelText('Score this share of traces')).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: 'Add condition' })
    ).not.toBeInTheDocument();
  });
});
