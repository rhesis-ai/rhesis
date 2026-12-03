import React from 'react';
import { render, screen, fireEvent } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import TestMetricDialog from '../TestMetricDialog';
import { turnTarget } from '@/utils/test-spec';

jest.mock('@/app/(protected)/metrics/components/MetricTargetBuilder', () => ({
  __esModule: true,
  default: () => <p>target builder</p>,
}));
jest.mock('@/app/(protected)/metrics/components/RuleFields', () => ({
  __esModule: true,
  default: () => <p>rule fields</p>,
}));
jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetOptions: () => ({
    data: {
      targets: [{ on: 'turn', label: 'Each turn', per_span: false }],
      operators: [{ op: '==', label: 'is', takes_value: true }],
    },
  }),
}));

const onSave = jest.fn();

function renderDialog(takenNames: string[] = []) {
  return render(
    <TestMetricDialog
      open
      metric={null}
      defaultTarget={turnTarget(1)}
      takenNames={takenNames}
      onClose={jest.fn()}
      onSave={onSave}
    />
  );
}

beforeEach(() => onSave.mockReset());

describe('TestMetricDialog', () => {
  it('adds a judge pinned to the turn it was opened from', () => {
    renderDialog();
    fireEvent.change(screen.getByRole('textbox', { name: /name/i }), {
      target: { value: 'Friendly' },
    });
    fireEvent.change(
      screen.getByRole('textbox', { name: /what the judge checks/i }),
      { target: { value: 'Is it friendly?' } }
    );
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    const metric = onSave.mock.calls[0][0];
    expect(metric).toMatchObject({
      name: 'Friendly',
      class_name: 'NumericJudge',
      evaluation_prompt: 'Is it friendly?',
      threshold: 0.5,
    });
    expect(metric.target.where[0]).toEqual({
      field: 'rhesis.turn.index',
      op: '==',
      value: 1,
    });
    expect(metric.id).toMatch(/[0-9a-f-]{36}/);
  });

  it('refuses a name another metric on the test has, with no axe violations', async () => {
    const { baseElement } = renderDialog(['Friendly']);
    fireEvent.change(screen.getByRole('textbox', { name: /name/i }), {
      target: { value: 'friendly' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
    expect(
      screen.getByText('Another metric on this test has this name.')
    ).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
    expect(await axe(baseElement)).toHaveNoViolations();
  });

  it('switches to a rule with no axe violations', async () => {
    const { baseElement } = renderDialog();
    fireEvent.click(screen.getByRole('button', { name: 'Rule' }));
    expect(screen.getByText('rule fields')).toBeInTheDocument();
    expect(await axe(baseElement)).toHaveNoViolations();
  });
});
