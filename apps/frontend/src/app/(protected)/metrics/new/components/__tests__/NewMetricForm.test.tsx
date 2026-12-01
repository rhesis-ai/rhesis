import React from 'react';
import {
  render,
  screen,
  waitFor,
  fireEvent,
  within,
  act,
} from '@testing-library/react';
import '@testing-library/jest-dom';
import NewMetricForm from '../NewMetricForm';

const mockCreateMetric = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn() }),
  usePathname: () => '/metrics/new',
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'tok', user: { id: 'user-1' } },
    status: 'authenticated',
  }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({ createMetric: mockCreateMetric }),
    getTagsClient: () => ({ assignTagToEntity: jest.fn() }),
    getModelsClient: () => ({ getModels: jest.fn() }),
  })),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: jest.fn() }),
}));

jest.mock('@/hooks/useLookups', () => ({
  useTypeLookups: () => ({
    data: [
      { id: 'mt-1', type_name: 'MetricType', type_value: 'custom-prompt' },
      { id: 'mt-rule', type_name: 'MetricType', type_value: 'rule' },
      { id: 'bt-1', type_name: 'BackendType', type_value: 'custom' },
      { id: 'bt-rhesis', type_name: 'BackendType', type_value: 'rhesis' },
    ],
  }),
  useMetricTargets: () => ({ data: mockTargetChoices }),
  useMetricTargetOptions: () => ({
    data: {
      targets: mockTargetChoices,
      operators: [
        { op: '==', takes_value: true, value_type: 'text' },
        { op: 'exists', takes_value: false, value_type: 'none' },
      ],
      special_fields: [{ field: 'kind', label: 'Kind' }],
    },
  }),
}));

const mockTargetChoices = [
  {
    on: 'turn',
    label: 'Each turn',
    description: 'Each exchange.',
    per_span: false,
  },
  {
    on: 'conversation',
    label: 'The conversation',
    description: 'The whole conversation.',
    per_span: false,
  },
  {
    on: 'tool_call',
    label: 'Each tool call',
    description: 'Each tool call.',
    per_span: true,
    span_kind: 'tool.invoke',
  },
];

const mockAvailabilityResult = {
  data: undefined,
  pending: false,
  isFetching: false,
  error: null,
};
jest.mock('@/hooks/useMetricTargetBuilder', () => ({
  TARGET_PREVIEW_TRACES: 50,
  TARGET_AVAILABILITY_DAYS: 7,
  useTargetAvailability: () => mockAvailabilityResult,
  useMetricTargetEstimate: () => mockAvailabilityResult,
  useSpanAttributeCatalogue: () => ({ data: undefined }),
  useMetricTargetPreview: () => ({
    data: undefined,
    pending: false,
    isFetching: false,
    isLoading: false,
    isPlaceholderData: false,
    error: null,
  }),
}));

function fillRequiredFields() {
  fireEvent.change(screen.getByRole('textbox', { name: /^Name/ }), {
    target: { value: 'Helpfulness' },
  });
  fireEvent.change(screen.getByLabelText(/Evaluation Prompt/), {
    target: { value: 'Is it helpful?' },
  });
  fireEvent.change(screen.getByLabelText(/Minimum Score/), {
    target: { value: '0' },
  });
  fireEvent.change(screen.getByLabelText(/Maximum Score/), {
    target: { value: '10' },
  });
  fireEvent.change(screen.getByLabelText(/Threshold Value/), {
    target: { value: '5' },
  });
}

async function submit() {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Create Metric' }));
  });
  await waitFor(() => expect(mockCreateMetric).toHaveBeenCalled());
  return mockCreateMetric.mock.calls[0][0];
}

describe('NewMetricForm target', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCreateMetric.mockResolvedValue({ id: 'metric-1' });
  });

  it('defaults to each turn', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);

    expect(screen.getByRole('radio', { name: 'Each turn' })).toHaveAttribute(
      'aria-checked',
      'true'
    );
    fillRequiredFields();
    const payload = await submit();

    expect(payload.config).toEqual({
      target: { on: 'turn' },
      judge_input: 'input_output',
    });
    expect(payload).not.toHaveProperty('metric_scope');
  });

  it('asks for a name only for per-span targets and sends it', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    const picker = screen.getByTestId('metric-target-builder');

    expect(within(picker).queryByLabelText('Name')).not.toBeInTheDocument();

    fillRequiredFields();
    fireEvent.click(screen.getByRole('radio', { name: 'Each tool call' }));
    fireEvent.change(within(picker).getByLabelText('Name'), {
      target: { value: ' search ' },
    });
    const payload = await submit();

    expect(payload.config).toEqual({
      target: { on: 'tool_call', name: 'search' },
      judge_input: 'input_output',
    });
  });

  it('drops the name when switching back to a whole-test target', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    const picker = screen.getByTestId('metric-target-builder');

    fireEvent.click(screen.getByRole('radio', { name: 'Each tool call' }));
    fireEvent.change(within(picker).getByLabelText('Name'), {
      target: { value: 'search' },
    });
    fireEvent.click(screen.getByRole('radio', { name: 'The conversation' }));
    fillRequiredFields();
    const payload = await submit();

    expect(payload.config).toEqual({
      target: { on: 'conversation' },
      judge_input: 'input_output',
    });
  });

  it('offers custom spans, starting from the preset kind it came from', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    const builder = screen.getByTestId('metric-target-builder');

    fillRequiredFields();
    fireEvent.click(
      within(builder).getByRole('radio', { name: 'Each tool call' })
    );
    fireEvent.click(
      within(builder).getByRole('radio', { name: 'Custom spans' })
    );
    const payload = await submit();

    expect(payload.config).toEqual({
      target: {
        on: 'span',
        where: [{ field: 'kind', op: '==', value: 'tool.invoke' }],
      },
      judge_input: 'input_output',
    });
  });

  it('lists the conditions on the confirmation step', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    const builder = screen.getByTestId('metric-target-builder');
    fillRequiredFields();
    fireEvent.click(
      within(builder).getByRole('radio', { name: 'Each tool call' })
    );
    fireEvent.click(
      within(builder).getByRole('radio', { name: 'Custom spans' })
    );
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    });

    expect(screen.getByTestId('confirm-target-conditions')).toHaveTextContent(
      'kind is tool.invoke'
    );
  });

  it('takes a refused target back to its condition row', async () => {
    const show = jest.fn();
    jest
      .spyOn(
        jest.requireMock('@/components/common/NotificationContext'),
        'useNotifications'
      )
      .mockReturnValue({ show });
    mockCreateMetric.mockRejectedValue(
      new Error(
        'API error: 422 - body: Value error, Invalid target: Condition 1: Write [0-9] instead'
      )
    );
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    fillRequiredFields();
    fireEvent.click(screen.getByRole('radio', { name: 'Each tool call' }));
    fireEvent.click(screen.getByRole('radio', { name: 'Custom spans' }));
    await submit();

    const row = await screen.findByRole('group', { name: 'Condition 1' });
    expect(within(row).getByTestId('target-condition-error')).toHaveTextContent(
      'Write [0-9] instead'
    );
    expect(show).toHaveBeenCalledWith(
      'The target was refused: Write [0-9] instead',
      { severity: 'error' }
    );
  });

  it('shows the create warnings', async () => {
    const show = jest.fn();
    jest
      .spyOn(
        jest.requireMock('@/components/common/NotificationContext'),
        'useNotifications'
      )
      .mockReturnValue({ show });
    mockCreateMetric.mockResolvedValue({
      id: 'metric-1',
      warnings: ['No recent span carries app.tier.'],
    });
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);

    fillRequiredFields();
    await submit();

    await waitFor(() =>
      expect(show).toHaveBeenCalledWith(
        'Metric created. No recent span carries app.tier.',
        { severity: 'warning' }
      )
    );
  });
});

describe('NewMetricForm judge input', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCreateMetric.mockResolvedValue({ id: 'metric-1' });
  });

  it('reads the input and output unless the trace is chosen', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);

    expect(
      screen.getByRole('radio', { name: 'The input and output' })
    ).toBeChecked();
    fireEvent.click(screen.getByRole('radio', { name: 'The trace' }));
    expect(screen.getByText(/cites the ones its score rests on/)).toBeVisible();
    fillRequiredFields();
    const payload = await submit();

    expect(payload.config).toEqual({
      target: { on: 'turn' },
      judge_input: 'trace',
    });
  });

  it('offers no choice for a rule', () => {
    render(<NewMetricForm type="rule" initialModels={[]} />);

    expect(
      screen.queryByRole('radiogroup', { name: 'The judge reads' })
    ).not.toBeInTheDocument();
  });
});

describe('NewMetricForm rule', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCreateMetric.mockResolvedValue({ id: 'metric-1' });
  });

  function nameIt() {
    fireEvent.change(screen.getByRole('textbox', { name: /^Name/ }), {
      target: { value: 'Response time' },
    });
  }

  it('shows rule settings instead of a prompt and model', () => {
    render(<NewMetricForm type="rule" initialModels={[]} />);

    expect(screen.getByRole('radio', { name: 'Field rule' })).toBeVisible();
    expect(
      screen.queryByLabelText(/Evaluation Prompt/)
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Evaluation Model/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Threshold Value/)).not.toBeInTheDocument();
    expect(
      screen.getByText('Passes when duration_ms <= 5000.')
    ).toBeInTheDocument();
  });

  it('posts a field rule with its config, target and statement', async () => {
    render(<NewMetricForm type="rule" initialModels={[]} />);
    nameIt();
    const payload = await submit();

    expect(payload).toMatchObject({
      name: 'Response time',
      class_name: 'FieldRule',
      ground_truth_required: false,
      metric_type_id: 'mt-rule',
      backend_type_id: 'bt-rhesis',
      score_type: 'numeric',
      min_score: 0,
      max_score: 1,
      threshold: 1,
      threshold_operator: '>=',
      evaluation_prompt: 'duration_ms <= 5000',
      config: {
        field: 'duration_ms',
        op: '<=',
        value: 5000,
        target: { on: 'turn' },
      },
    });
    expect(payload).not.toHaveProperty('model_id');
  });

  it('refuses a comparison with a value that is not a number', async () => {
    render(<NewMetricForm type="rule" initialModels={[]} />);
    nameIt();
    fireEvent.change(screen.getByLabelText('Value'), {
      target: { value: 'fast' },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    });

    expect(screen.getByRole('alert')).toHaveTextContent('Enter a number');
    expect(mockCreateMetric).not.toHaveBeenCalled();
  });

  it('limits a response rule to targets with an expected response', async () => {
    render(<NewMetricForm type="rule" initialModels={[]} />);
    const targets = screen.getByRole('radiogroup', { name: 'Start from' });
    fireEvent.click(
      within(targets).getByRole('radio', { name: 'Each tool call' })
    );

    fireEvent.click(screen.getByRole('radio', { name: 'Response rule' }));

    expect(
      within(targets).queryByRole('radio', { name: 'Each tool call' })
    ).not.toBeInTheDocument();
    expect(
      within(targets).queryByRole('radio', { name: 'The conversation' })
    ).not.toBeInTheDocument();
    expect(
      within(targets).getByRole('radio', { name: 'Each turn' })
    ).toHaveAttribute('aria-checked', 'true');

    nameIt();
    const payload = await submit();
    expect(payload).toMatchObject({
      class_name: 'ResponseRule',
      ground_truth_required: true,
      config: { match: 'exact', target: { on: 'turn' } },
    });
  });
});
