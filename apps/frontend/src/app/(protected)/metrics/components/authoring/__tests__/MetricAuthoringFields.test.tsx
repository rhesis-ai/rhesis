import React from 'react';
import { render, screen, fireEvent, within } from '@/test-utils';
import '@testing-library/jest-dom';
import MetricAuthoringFields from '../MetricAuthoringFields';
import { MODEL_TYPES } from '@/constants/model-types';
import type { Model } from '@/utils/api-client/interfaces/model';
import { initialMetricForm, type MetricForm } from '@/utils/metric-form';

jest.mock('@/app/(protected)/metrics/components/MetricTargetBuilder', () => ({
  __esModule: true,
  default: () => <p>target builder</p>,
}));
jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'authenticated' }),
}));
const mockShow = jest.fn();
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

const decisionModel = {
  id: 'jev',
  name: 'Jev',
  description: 'Decides',
  model_type: MODEL_TYPES.DECISION,
} as unknown as Model;

function Harness({ start }: { start: Partial<MetricForm> }) {
  const [form, setForm] = React.useState({ ...initialMetricForm, ...start });
  return (
    <>
      <MetricAuthoringFields
        value={form}
        onChange={setForm}
        isRule={false}
        models={[decisionModel]}
        showErrors={false}
        backendType="custom"
        allTargets={[]}
      />
      <output data-testid="form">{JSON.stringify(form)}</output>
    </>
  );
}

const formNow = () =>
  JSON.parse(screen.getByTestId('form').textContent ?? '{}') as MetricForm;

describe('MetricAuthoringFields', () => {
  beforeEach(() => mockShow.mockReset());

  it('moves the score type to categorical when a decision model is picked', () => {
    render(<Harness start={{}} />);
    fireEvent.mouseDown(
      screen.getByRole('combobox', { name: /evaluation model/i })
    );
    fireEvent.click(within(screen.getByRole('listbox')).getByText('Jev'));
    expect(formNow()).toMatchObject({
      model_id: 'jev',
      score_type: 'categorical',
    });
    expect(mockShow).toHaveBeenCalled();
  });

  it('drops a decision model when the score type leaves categorical', () => {
    render(<Harness start={{ model_id: 'jev', score_type: 'categorical' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Numeric' }));
    expect(formNow()).toMatchObject({ model_id: '', score_type: 'numeric' });
  });

  it('hides the scoring and input of a judge whose class sets them', () => {
    render(
      <MetricAuthoringFields
        value={initialMetricForm}
        onChange={jest.fn()}
        isRule={false}
        models={[]}
        showErrors={false}
        backendType="rhesis"
        allTargets={[]}
        judgeClass="TrajectoryJudge"
      />
    );
    expect(screen.queryByText('Result Configuration')).toBeNull();
    expect(screen.queryByTestId('judge-input-field')).toBeNull();
    expect(
      screen.getByRole('textbox', { name: /evaluation prompt/i })
    ).toBeInTheDocument();
  });
});
