import React from 'react';
import { render, screen, fireEvent, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import TestMetricDialog from '../TestMetricDialog';
import type { TestMetric } from '@/utils/api-client/interfaces/test-spec';
import { replyTarget } from '@/utils/test-spec';

jest.setTimeout(30000);

const mockBuilder = jest.fn();
jest.mock('@/app/(protected)/metrics/components/MetricTargetBuilder', () => ({
  __esModule: true,
  default: (props: unknown) => {
    mockBuilder(props);
    return <p>target builder</p>;
  },
}));
jest.mock('@/app/(protected)/metrics/components/RuleFields', () => ({
  __esModule: true,
  default: () => <p>rule fields</p>,
}));
jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'authenticated' }),
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));
jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetOptions: () => ({
    data: {
      targets: [{ on: 'reply', label: 'Each reply', per_span: false }],
      operators: [{ op: '==', label: 'is', takes_value: true }],
    },
  }),
}));
jest.mock('@/hooks/useModels', () => ({
  useModels: () => ({
    data: [{ id: 'm-1', name: 'Judge model', description: 'A judge' }],
    isPending: false,
  }),
}));

const onSave = jest.fn();

function renderDialog(
  takenNames: string[] = [],
  metric: TestMetric | null = null
) {
  return render(
    <TestMetricDialog
      open
      metric={metric}
      defaultTarget={replyTarget(1)}
      takenNames={takenNames}
      onClose={jest.fn()}
      onSave={onSave}
    />
  );
}

function type(name: RegExp, value: string) {
  fireEvent.change(screen.getByRole('textbox', { name }), {
    target: { value },
  });
}

beforeEach(() => {
  onSave.mockReset();
  mockBuilder.mockReset();
});

describe('TestMetricDialog', () => {
  it('adds a judge pinned to the reply it was opened from', () => {
    renderDialog();
    type(/^name/i, 'Friendly');
    type(/evaluation prompt/i, 'Is it friendly?');
    type(/step 1/i, 'Read the reply');
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    const metric = onSave.mock.calls[0][0];
    expect(metric).toMatchObject({
      name: 'Friendly',
      class_name: 'NumericJudge',
      evaluation_prompt: 'Is it friendly?',
      evaluation_steps: 'Step 1:\nRead the reply',
      score_type: 'numeric',
      min_score: 0,
      max_score: 1,
      threshold: 0.5,
      threshold_operator: '>=',
      parameters: { judge_input: 'input_output' },
    });
    expect(metric.target.where[0]).toEqual({
      field: 'rhesis.turn.index',
      op: '==',
      value: 1,
    });
    expect(metric.id).toMatch(/[0-9a-f-]{36}/);
    // Project-only fields aren't offered.
    expect(screen.queryByRole('combobox', { name: /tags/i })).toBeNull();
    // The target builder gets the estimate the project form gives it.
    expect(mockBuilder.mock.lastCall[0]).toMatchObject({
      estimateFor: {
        metric: {
          backend_type: 'rhesis',
          evaluation_prompt: 'Is it friendly?',
        },
      },
    });
  });

  it('saves a categorical judge with its model and what it reads', () => {
    renderDialog();
    type(/^name/i, 'Tone');
    type(/evaluation prompt/i, 'How is the tone?');
    fireEvent.click(screen.getByRole('button', { name: 'Categorical' }));
    const categories = screen.getByRole('combobox', { name: /categories/i });
    for (const category of ['Warm', 'Cold']) {
      fireEvent.change(categories, { target: { value: category } });
      fireEvent.keyDown(categories, { key: 'Enter' });
    }
    fireEvent.click(
      screen.getByRole('button', { name: 'Warm', pressed: false })
    );
    fireEvent.click(screen.getByRole('button', { name: /the trace/i }));
    fireEvent.mouseDown(
      screen.getByRole('combobox', { name: /evaluation model/i })
    );
    fireEvent.click(
      within(screen.getByRole('listbox')).getByText('Judge model')
    );
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    expect(onSave.mock.calls[0][0]).toMatchObject({
      class_name: 'CategoricalJudge',
      score_type: 'categorical',
      categories: ['Warm', 'Cold'],
      passing_categories: ['Warm'],
      parameters: { judge_input: 'trace', model_id: 'm-1' },
    });
  });

  it('keeps an edited own-class judge’s id, class, scoring and input', () => {
    renderDialog([], {
      id: '00000000-0000-4000-8000-000000000001',
      name: 'Path',
      class_name: 'TrajectoryJudge',
      backend: 'rhesis',
      evaluation_prompt: 'Did it take a sensible path?',
      score_type: 'numeric',
      min_score: 0,
      max_score: 1,
      threshold: 0.7,
    });
    expect(
      screen.getByRole('textbox', { name: /evaluation prompt/i })
    ).toHaveValue('Did it take a sensible path?');
    // Its class sets how it scores and what it reads.
    expect(screen.queryByText('Result Configuration')).toBeNull();
    expect(screen.queryByTestId('judge-input-field')).toBeNull();
    type(/^name/i, 'Path taken');
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    const saved = onSave.mock.calls[0][0];
    expect(saved).toMatchObject({
      id: '00000000-0000-4000-8000-000000000001',
      name: 'Path taken',
      class_name: 'TrajectoryJudge',
      threshold: 0.7,
    });
    expect(saved.parameters).not.toHaveProperty('judge_input');
  });

  it('refuses a name another metric on the test has, with no axe violations', async () => {
    const { baseElement } = renderDialog(['Friendly']);
    type(/^name/i, 'friendly');
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    expect(
      screen.getByText('Another metric on this test has this name.')
    ).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
    expect(await axe(baseElement)).toHaveNoViolations();
  });

  it('holds a judge with no prompt', () => {
    renderDialog();
    type(/^name/i, 'Friendly');
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    expect(
      screen.getByText('Evaluation prompt is required')
    ).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  it('switches to a rule with no axe violations', async () => {
    const { baseElement } = renderDialog();
    fireEvent.click(screen.getByRole('button', { name: 'Rule' }));
    expect(screen.getByText('rule fields')).toBeInTheDocument();
    expect(
      screen.queryByRole('textbox', { name: /evaluation prompt/i })
    ).toBeNull();
    expect(await axe(baseElement)).toHaveNoViolations();
  });
});
