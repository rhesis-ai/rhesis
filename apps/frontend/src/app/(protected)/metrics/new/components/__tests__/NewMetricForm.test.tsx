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

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush }),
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

jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({ activeProject: { id: 'project-1' } }),
}));

// Monaco doesn't run in jsdom.
jest.mock('../../../components/PythonEditor', () => ({
  __esModule: true,
  default: ({
    value,
    onChange,
  }: {
    value: string;
    onChange?: (v: string) => void;
  }) => (
    <textarea
      aria-label="Python code"
      value={value}
      onChange={e => onChange?.(e.target.value)}
    />
  ),
}));

jest.mock('@/hooks/useLookups', () => ({
  useTypeLookups: () => ({
    data: [
      { id: 'mt-1', type_name: 'MetricType', type_value: 'custom-prompt' },
      { id: 'mt-rule', type_name: 'MetricType', type_value: 'rule' },
      { id: 'mt-code', type_name: 'MetricType', type_value: 'custom-code' },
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
const mockDescribe = {
  mutate: jest.fn(),
  reset: jest.fn(),
  isPending: false,
  data: undefined as unknown,
  error: null as Error | null,
};
const mockEndpoints: { id: string; name: string }[] = [];
jest.mock('@/hooks/useEndpoints', () => ({
  useEndpoints: () => ({ data: mockEndpoints }),
}));
jest.mock('@/hooks/useMetricTargetBuilder', () => ({
  TARGET_PREVIEW_TRACES: 50,
  TARGET_AVAILABILITY_DAYS: 7,
  useTargetAvailability: () => mockAvailabilityResult,
  useSpanAttributeCatalogue: () => ({ data: undefined }),
  useDescribeTarget: () => mockDescribe,
  useMetricTargetPreview: () => ({
    data: undefined,
    targetStale: false,
    estimateStale: false,
    isFetching: false,
    isLoading: false,
    error: null,
  }),
  useTargetWords: () => ({ data: undefined, error: null, pending: false }),
  usePreloadTargetWords: () => undefined,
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

function chooseCustomSpansFromToolCalls(builder: HTMLElement) {
  fireEvent.click(
    within(builder).getByRole('button', { name: 'A step inside your agent' })
  );
  fireEvent.click(
    within(builder).getByRole('button', { name: 'More targets' })
  );
  fireEvent.click(
    within(builder).getByRole('button', { name: 'Custom spans' })
  );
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

describe('NewMetricForm header', () => {
  it.each([
    ['unknown', 'LLM-as-a-Judge'],
    ['custom-prompt', 'LLM-as-a-Judge'],
    ['rule', 'Rule-based check'],
    ['custom-code', 'Custom code'],
  ])('names the type under the title for ?type=%s', (type, label) => {
    render(<NewMetricForm type={type} initialModels={[]} />);

    expect(
      screen.getByRole('heading', { level: 1, name: 'Create Metric' })
    ).toBeInTheDocument();
    expect(screen.getByText(label)).toBeInTheDocument();
  });
});

describe('NewMetricForm target', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockCreateMetric.mockResolvedValue({ id: 'metric-1' });
  });

  it('defaults to each turn', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);

    expect(screen.getByRole('button', { name: 'Each turn' })).toHaveAttribute(
      'aria-pressed',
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

  it('asks which one only for a step and sends its name', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    const picker = screen.getByTestId('metric-target-builder');

    expect(
      within(picker).queryByLabelText('Which one?')
    ).not.toBeInTheDocument();

    fillRequiredFields();
    fireEvent.click(
      screen.getByRole('button', { name: 'A step inside your agent' })
    );
    fireEvent.change(within(picker).getByLabelText('Which one?'), {
      target: { value: ' search ' },
    });
    fireEvent.keyDown(
      within(picker).getByRole('combobox', { name: 'Which one?' }),
      {
        key: 'Enter',
      }
    );
    const payload = await submit();

    expect(payload.config).toEqual({
      target: { on: 'tool_call', name: 'search' },
      judge_input: 'input_output',
    });
  });

  it('drops the name when switching back to a whole-test target', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    const picker = screen.getByTestId('metric-target-builder');

    fireEvent.click(
      screen.getByRole('button', { name: 'A step inside your agent' })
    );
    fireEvent.change(within(picker).getByLabelText('Which one?'), {
      target: { value: 'search' },
    });
    fireEvent.keyDown(
      within(picker).getByRole('combobox', { name: 'Which one?' }),
      {
        key: 'Enter',
      }
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'The whole conversation' })
    );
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
    chooseCustomSpansFromToolCalls(builder);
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
    chooseCustomSpansFromToolCalls(builder);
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
    chooseCustomSpansFromToolCalls(screen.getByTestId('metric-target-builder'));
    await submit();

    const row = await screen.findByRole('group', { name: 'Condition 1' });
    expect(within(row).getByTestId('target-condition-error')).toHaveTextContent(
      'Write [0-9] instead'
    );
    expect(show).not.toHaveBeenCalled();
  });

  it('shows refused code once, under the editor', async () => {
    const show = jest.fn();
    jest
      .spyOn(
        jest.requireMock('@/components/common/NotificationContext'),
        'useNotifications'
      )
      .mockReturnValue({ show });
    mockCreateMetric.mockRejectedValue(
      Object.assign(new Error('Line 2: Opens a socket'), { status: 422 })
    );
    render(<NewMetricForm type="custom-code" initialModels={[]} />);
    fireEvent.change(screen.getByRole('textbox', { name: /^Name/ }), {
      target: { value: 'Order number check' },
    });
    await submit();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Opens a socket'
    );
    expect(show).not.toHaveBeenCalled();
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

    const judge = screen.getByTestId('judge-section');
    expect(
      within(judge).getByRole('button', { name: 'Input and output' })
    ).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(within(judge).getByRole('button', { name: 'The trace' }));
    expect(screen.getByText(/cites the ones its score rests on/)).toBeVisible();
    fillRequiredFields();
    const payload = await submit();

    expect(payload.config).toEqual({
      target: { on: 'turn' },
      judge_input: 'trace',
    });
  });

  it('keeps the result explanation in the Judge section, named by its label', () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);

    const judge = screen.getByTestId('judge-section');
    fireEvent.change(
      within(judge).getByRole('textbox', { name: 'Result explanation' }),
      { target: { value: 'Name the policy rule it breaks.' } }
    );
    expect(
      within(screen.getByTestId('target-section')).queryByRole('textbox', {
        name: 'Result explanation',
      })
    ).not.toBeInTheDocument();
  });

  it('drops the targets with no expected response when the prompt names it', () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    const targets = screen.getByRole('group', {
      name: 'What should this metric judge?',
    });
    const conversation = { name: 'The whole conversation' };
    expect(within(targets).getByRole('button', conversation)).toBeVisible();

    fireEvent.change(screen.getByLabelText(/Evaluation Prompt/), {
      target: { value: 'Same as {{ expected.response }}?' },
    });

    expect(
      within(targets).queryByRole('button', conversation)
    ).not.toBeInTheDocument();
    expect(
      within(targets).getByRole('button', { name: 'Each turn' })
    ).toBeVisible();
  });

  it('offers no choice for a rule', () => {
    render(<NewMetricForm type="rule" initialModels={[]} />);

    expect(
      screen.queryByRole('group', { name: 'The judge reads' })
    ).not.toBeInTheDocument();
    expect(screen.queryByTestId('judge-section')).not.toBeInTheDocument();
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
    const targets = () =>
      screen.getByRole('group', { name: 'What should this metric judge?' });
    fireEvent.click(
      within(targets()).getByRole('button', {
        name: 'A step inside your agent',
      })
    );

    fireEvent.click(screen.getByRole('radio', { name: 'Response rule' }));

    expect(
      within(targets()).queryByRole('button', {
        name: 'A step inside your agent',
      })
    ).not.toBeInTheDocument();
    expect(
      within(targets()).queryByRole('button', {
        name: 'The whole conversation',
      })
    ).not.toBeInTheDocument();
    expect(
      within(targets()).getByRole('button', { name: 'Each turn' })
    ).toHaveAttribute('aria-pressed', 'true');

    nameIt();
    const payload = await submit();
    expect(payload).toMatchObject({
      class_name: 'ResponseRule',
      ground_truth_required: true,
      config: { match: 'exact', target: { on: 'turn' } },
    });
  });

  it('goes to the list with the new metric at the top', async () => {
    render(<NewMetricForm type="custom-prompt" initialModels={[]} />);
    fillRequiredFields();
    await submit();

    await waitFor(() =>
      expect(mockPush).toHaveBeenCalledWith('/metrics?sort=newest')
    );
  });
});
