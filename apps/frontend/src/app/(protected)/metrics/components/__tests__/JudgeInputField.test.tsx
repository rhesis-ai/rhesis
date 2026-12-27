import React from 'react';
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import '@testing-library/jest-dom';
import { JudgeInputSection } from '../JudgeInputField';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';

const mockUpdateMetric = jest.fn();
const mockGetMetric = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({
      updateMetric: mockUpdateMetric,
      getMetric: mockGetMetric,
    }),
  })),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

function metric(overrides: Partial<MetricDetail>): MetricDetail {
  return {
    id: 'metric-1',
    name: 'Refund policy',
    class_name: 'NumericJudge',
    config: { target: { on: 'run' } },
    ...overrides,
  } as MetricDetail;
}

describe('JudgeInputSection', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetMetric.mockResolvedValue(metric({}));
  });

  it('shows what the judge reads', () => {
    render(
      <JudgeInputSection metric={metric({})} editable onSaved={jest.fn()} />
    );

    expect(screen.getByText('Input and output')).toBeInTheDocument();
  });

  it('saves the trace, keeping the target', async () => {
    const onSaved = jest.fn();
    render(
      <JudgeInputSection metric={metric({})} editable onSaved={onSaved} />
    );

    fireEvent.click(screen.getByRole('button', { name: /edit/i }));
    fireEvent.click(screen.getByRole('button', { name: 'The trace' }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /save/i }));
    });

    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(mockUpdateMetric).toHaveBeenCalledWith('metric-1', {
      config: { target: { on: 'run' }, judge_input: 'trace' },
      ground_truth_required: false,
    });
  });

  it('saves that it needs a reference answer', async () => {
    render(
      <JudgeInputSection metric={metric({})} editable onSaved={jest.fn()} />
    );
    expect(
      screen.queryByText('Needs a reference answer')
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /edit/i }));
    const field = screen.getByRole('switch', {
      name: 'Needs a reference answer',
    });
    // Off doesn't hide the expected response from the judge.
    expect(field).toHaveAccessibleDescription(/sees the expected response/);
    fireEvent.click(field);
    expect(field).toHaveAccessibleDescription(/"not applicable"/);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /save/i }));
    });

    expect(mockUpdateMetric).toHaveBeenCalledWith('metric-1', {
      config: { target: { on: 'run' }, judge_input: 'input_output' },
      ground_truth_required: true,
    });
  });

  it('explains why a step has no reference answer', () => {
    render(
      <JudgeInputSection
        metric={metric({ config: { target: { on: 'tool_call' } } })}
        editable
        onSaved={jest.fn()}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: /edit/i }));

    const field = screen.getByRole('switch', {
      name: 'Needs a reference answer',
    });
    expect(field).toBeDisabled();
    expect(field).toHaveAccessibleDescription(
      /judge each turn, the conversation or the whole run/
    );
  });

  it('says so when it needs one', () => {
    render(
      <JudgeInputSection
        metric={metric({ ground_truth_required: true })}
        editable
        onSaved={jest.fn()}
      />
    );

    expect(screen.getByText('Needs a reference answer')).toBeVisible();
  });

  it('switching back sends the input and output', async () => {
    render(
      <JudgeInputSection
        metric={metric({
          config: { target: { on: 'run' }, judge_input: 'trace' },
        })}
        editable
        onSaved={jest.fn()}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /edit/i }));
    fireEvent.click(screen.getByRole('button', { name: 'Input and output' }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /save/i }));
    });

    await waitFor(() =>
      expect(mockUpdateMetric).toHaveBeenCalledWith('metric-1', {
        config: { target: { on: 'run' }, judge_input: 'input_output' },
        ground_truth_required: false,
      })
    );
  });

  it('the Trajectory Judge always reads the trace', () => {
    render(
      <JudgeInputSection
        metric={metric({ class_name: 'TrajectoryJudge' })}
        editable
        onSaved={jest.fn()}
      />
    );

    expect(screen.getByText('The trace')).toBeInTheDocument();
    expect(
      screen.getByText('This judge always reads the trace.')
    ).toBeVisible();
    expect(
      screen.queryByRole('button', { name: /edit/i })
    ).not.toBeInTheDocument();
  });

  it('is left out for metrics that are not judges', () => {
    const { container } = render(
      <JudgeInputSection
        metric={metric({ class_name: 'FieldRule' })}
        editable
        onSaved={jest.fn()}
      />
    );

    expect(container).toBeEmptyDOMElement();
  });
});
