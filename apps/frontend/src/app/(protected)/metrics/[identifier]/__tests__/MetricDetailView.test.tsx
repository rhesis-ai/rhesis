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
import userEvent from '@testing-library/user-event';
import { MetricDetailView } from '../MetricDetailView';
import type { MetricDetail } from '@/utils/api-client/interfaces/metric';

const mockGetMetric = jest.fn();
const mockUpdateMetric = jest.fn();
const mockCreateMetric = jest.fn();
const mockNotify = jest.fn();
const mockGetModels = jest.fn();

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'tok', user: { id: 'user-1' } },
    status: 'authenticated',
  }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getMetricsClient: () => ({
      getMetric: mockGetMetric,
      updateMetric: mockUpdateMetric,
      createMetric: mockCreateMetric,
    }),
    getModelsClient: () => ({
      getModels: mockGetModels,
    }),
  })),
}));

jest.mock('@/utils/api-client/tags-client', () => ({
  TagsClient: jest.fn().mockImplementation(() => ({
    assignTagToEntity: jest.fn(),
    removeTagFromEntity: jest.fn(),
  })),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockNotify }),
}));

// Always allow editing — capability checks are not the focus of this test.
jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: jest.requireActual('@/utils/affordances').can,
}));

let mockTargetsPending = false;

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
  },
  {
    on: 'retrieval',
    label: 'Each retrieval',
    description: 'Each retrieval.',
    per_span: true,
  },
];
const mockOperators = [
  { op: '==', takes_value: true, value_type: 'text' },
  { op: '!=', takes_value: true, value_type: 'text' },
  { op: 'exists', takes_value: false, value_type: 'none' },
];

jest.mock('@/hooks/useLookups', () => ({
  useMetricTargets: () => ({
    isPending: mockTargetsPending,
    data: mockTargetsPending ? undefined : mockTargetChoices,
  }),
  useMetricTargetOptions: () => ({
    isPending: mockTargetsPending,
    data: mockTargetsPending
      ? undefined
      : {
          targets: mockTargetChoices,
          operators: mockOperators,
          special_fields: [{ field: 'kind', label: 'Kind' }],
        },
  }),
}));

const mockPreview = jest.fn();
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
  useMetricTargetEstimate: () => mockAvailabilityResult,
  useSpanAttributeCatalogue: () => ({ data: undefined }),
  useDescribeTarget: () => mockDescribe,
  useMetricTargetPreview: (...args: unknown[]) => mockPreview(...args),
  useTargetWords: () => ({ data: undefined, error: null, pending: false }),
  usePreloadTargetWords: () => undefined,
}));
mockPreview.mockReturnValue({
  data: undefined,
  pending: false,
  isFetching: false,
  isLoading: false,
  isPlaceholderData: false,
  error: null,
});

jest.mock('@/hooks/useDocumentTitle', () => ({
  useDocumentTitle: jest.fn(),
}));

jest.mock('@/utils/entity-helpers', () => ({
  generateCopyName: (name: string) => `${name} (copy)`,
}));

const mockMetric = {
  id: 'metric-1',
  permitted_actions: ['metric:update', 'metric:delete'],
  name: 'Test Metric',
  description: 'Test description',
  tags: [],
  evaluation_prompt: 'Test prompt',
  evaluation_steps: 'Step 1:\nFirst step\n---\nStep 2:\nSecond step',
  reasoning: 'Test reasoning',
  score_type: 'numeric' as const,
  min_score: 0,
  max_score: 10,
  threshold: 5,
  threshold_operator: '>=' as const,
  explanation: 'Test explanation',
  ground_truth_required: false,
  context_required: false,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  metric_type: { id: 'mt-1', type_name: 'MetricType', type_value: 'numeric' },
  backend_type: { id: 'bt-1', type_name: 'BackendType', type_value: 'rhesis' },
  config: { target: { on: 'turn' } },
  supported_targets: ['turn', 'conversation', 'tool_call'],
  categories: [],
  passing_categories: [],
  model_id: 'model-1',
} as unknown as MetricDetail;

async function renderAndViewMetric() {
  await act(async () => {
    render(<MetricDetailView metricId="metric-1" />);
  });
  // The component renders `metric.name` in multiple places (breadcrumb label,
  // page heading via PageLayout's title prop, and a Typography in detailBody).
  // Query by role+level to target the unique h1 rendered by PageLayout, which
  // avoids `getByText`'s "Found multiple elements" error while still verifying
  // the metric loaded.
  await waitFor(() =>
    expect(
      screen.getByRole('heading', { name: 'Test Metric', level: 1 })
    ).toBeInTheDocument()
  );
}

function findEvaluationEditButton(): HTMLElement {
  const heading = screen.getByText('Evaluation Process');
  const card = heading.closest('.MuiPaper-root');
  if (!card) {
    throw new Error('Could not find SectionCard Paper for Evaluation Process');
  }
  return within(card as HTMLElement).getByRole('button', { name: /^edit$/i });
}

function targetCard(): HTMLElement {
  const card = screen
    .getByText('The part of the trace this metric looks at')
    .closest('.MuiPaper-root');
  if (!card) throw new Error('Target card not found');
  return card as HTMLElement;
}

/**
 * Issue #1045: Evaluation step fields reset on adding new step.
 *
 * Root cause: populateFieldRefs scheduled a setTimeout(0) that captured the
 * original stepsWithIds closure and overwrote the step input DOM values with
 * the original metric content. When the macrotask fired after the user had
 * already typed new text (and often after clicking "Add Step"), the typed text
 * was silently discarded.
 *
 * Fix: the setTimeout block is redundant — defaultValue already seeds the DOM
 * value on mount, and the inputRef callback registers synchronously. Removing
 * the setTimeout eliminates the stale-closure overwrite.
 */
describe('MetricDetailView — evaluation steps (issue #1045)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetMetric.mockResolvedValue(mockMetric);
    mockGetModels.mockResolvedValue({ data: [] });
    mockUpdateMetric.mockResolvedValue({});
  });

  it('loads existing step values from the metric when entering edit mode', async () => {
    await renderAndViewMetric();

    await act(async () => {
      fireEvent.click(findEvaluationEditButton());
    });

    const firstStep = screen.getByPlaceholderText(
      /Step 1: Describe this evaluation step/i
    );
    expect(firstStep).toHaveValue('First step');

    const secondStep = screen.getByPlaceholderText(
      /Step 2: Describe this evaluation step/i
    );
    expect(secondStep).toHaveValue('Second step');
  });

  it('preserves evaluation step text when adding a new step (issue #1045)', async () => {
    await renderAndViewMetric();

    // Enter edit mode — this is where the buggy setTimeout(0) was scheduled.
    await act(async () => {
      fireEvent.click(findEvaluationEditButton());
    });

    const firstStep = screen.getByPlaceholderText(
      /Step 1: Describe this evaluation step/i
    );

    // Simulate the user typing new text into the first step.
    fireEvent.change(firstStep, { target: { value: 'my edited text' } });
    expect(firstStep).toHaveValue('my edited text');

    // Click "Add Step" — this is the action that triggered the reset in #1045.
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /add step/i }));
    });

    // Yield to the event loop so any pending setTimeout(0) macrotask fires.
    // With the bug present, this is where the stale closure overwrites the
    // user's typed text with the original metric content.
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 10));
    });

    expect(firstStep).toHaveValue('my edited text');
  });

  it('preserves evaluation step text when removing a step', async () => {
    await renderAndViewMetric();

    await act(async () => {
      fireEvent.click(findEvaluationEditButton());
    });

    const firstStep = screen.getByPlaceholderText(
      /Step 1: Describe this evaluation step/i
    );
    fireEvent.change(firstStep, { target: { value: 'edited first step' } });

    // Remove the second step — an adjacent code path that must also preserve
    // the text already entered in the remaining step inputs.
    // IconButton wrapping <DeleteIcon /> has no aria-label (pre-existing a11y
    // debt, out of scope for #1045), so query by icon testid and walk up to
    // the button ancestor.
    const deleteIcons = screen.getAllByTestId('DeleteIcon');
    const deleteButtons = deleteIcons
      .map(icon => icon.closest('button'))
      .filter((button): button is HTMLButtonElement => button !== null);
    // The second step's delete button is the last one rendered before "Add Step".
    await act(async () => {
      fireEvent.click(deleteButtons[deleteButtons.length - 1]);
    });

    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 10));
    });

    expect(firstStep).toHaveValue('edited first step');
  });
});

// Issue #3011: metrics written by the API, the Architect or the seed data store
// steps as a plain numbered list, not the UI's "Step N:" / "---" format.
describe('MetricDetailView — evaluation step formats (issue #3011)', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetModels.mockResolvedValue({ data: [] });
    mockUpdateMetric.mockResolvedValue({});
  });

  it('shows each item of a numbered list as its own step', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      evaluation_steps:
        '1. Read every assistant turn.\n2. Mark each user turn that asks for help.\n3. Score the conversation.',
    });
    await renderAndViewMetric();

    expect(screen.getByText('Read every assistant turn.')).toBeInTheDocument();
    expect(
      screen.getByText('Mark each user turn that asks for help.')
    ).toBeInTheDocument();
    expect(screen.getByText('Score the conversation.')).toBeInTheDocument();
  });

  it('loads a numbered list as separate steps when editing', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      evaluation_steps: '1. First step\n2. Second step',
    });
    await renderAndViewMetric();

    await act(async () => {
      fireEvent.click(findEvaluationEditButton());
    });

    expect(
      screen.getByPlaceholderText(/Step 1: Describe this evaluation step/i)
    ).toHaveValue('First step');
    expect(
      screen.getByPlaceholderText(/Step 2: Describe this evaluation step/i)
    ).toHaveValue('Second step');
  });

  it('does not show a step number twice', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      evaluation_steps:
        'Step 1:\n1. Find the first claim.\n---\nStep 2:\n2. Check it.',
    });
    await renderAndViewMetric();

    expect(screen.getByText('Find the first claim.')).toBeInTheDocument();
    expect(screen.getByText('Check it.')).toBeInTheDocument();
  });

  it('saves edited numbered-list steps in the separator format', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      evaluation_steps: '1. First step\n2. Second step',
    });
    await renderAndViewMetric();

    await act(async () => {
      fireEvent.click(findEvaluationEditButton());
    });
    const secondStep = screen.getByPlaceholderText(
      /Step 2: Describe this evaluation step/i
    );
    fireEvent.change(secondStep, { target: { value: 'Edited second step' } });
    // Save is enabled on blur, when the component re-checks for changes.
    await act(async () => {
      fireEvent.blur(secondStep);
    });
    const card = screen
      .getByText('Evaluation Process')
      .closest('.MuiPaper-root');
    await act(async () => {
      fireEvent.click(
        within(card as HTMLElement).getByRole('button', { name: /^save$/i })
      );
    });

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1]).toMatchObject({
      evaluation_steps: 'Step 1:\nFirst step\n---\nStep 2:\nEdited second step',
    });
  });

  it('edits a prompt that names a value, and drops the edit on cancel', async () => {
    const user = userEvent.setup();
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      evaluation_prompt: 'Same as {{ expected.response }}?',
    });
    await renderAndViewMetric();
    expect(screen.getByText('@Expected response')).toBeInTheDocument();
    const edit = async () => {
      await act(async () => {
        fireEvent.click(findEvaluationEditButton());
      });
      return screen.getByRole('textbox', { name: 'Evaluation Prompt' });
    };
    const press = async (name: RegExp) => {
      const card = screen
        .getByText('Evaluation Process')
        .closest('.MuiPaper-root') as HTMLElement;
      await act(async () => {
        fireEvent.click(within(card).getByRole('button', { name }));
      });
    };

    let prompt = await edit();
    expect(prompt).toHaveValue('Same as @Expected response?');
    await user.type(prompt, ' Thrown away');
    await press(/^cancel$/i);

    prompt = await edit();
    expect(prompt).toHaveValue('Same as @Expected response?');
    await user.type(prompt, ' Be strict.');
    await press(/^save$/i);

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1]).toMatchObject({
      evaluation_prompt: 'Same as {{ expected.response }}? Be strict.',
    });
  });

  it('puts the metric back on the default model with an explicit null', async () => {
    mockGetModels.mockResolvedValue({
      data: [{ id: 'model-1', name: 'Judge', description: '' }],
    });
    await renderAndViewMetric();
    await act(async () => {
      fireEvent.click(findEvaluationEditButton());
    });

    fireEvent.mouseDown(screen.getByLabelText('Model'));
    fireEvent.click(
      await screen.findByRole('option', { name: /Default model/ })
    );
    const card = screen
      .getByText('Evaluation Process')
      .closest('.MuiPaper-root');
    await act(async () => {
      fireEvent.click(
        within(card as HTMLElement).getByRole('button', { name: /^save$/i })
      );
    });

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1]).toMatchObject({ model_id: null });
  });
});

it('shows a metric kept in a file without its edit buttons, but with tags', async () => {
  mockGetMetric.mockResolvedValue({
    ...mockMetric,
    permitted_actions: [],
    kept_in_file: { repo: 'github.com/acme/shop', path: 'plans.yaml' },
  });
  mockGetModels.mockResolvedValue({ data: [] });
  await renderAndViewMetric();
  expect(
    screen.getByText(/managed in github.com\/acme\/shop/)
  ).toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: /^edit$/i })
  ).not.toBeInTheDocument();
  expect(screen.getByLabelText('Tags')).toBeEnabled();
});

describe('MetricDetailView — framework metrics', () => {
  const frameworkMetric = {
    ...mockMetric,
    name: 'Test Metric',
    evaluation_prompt: '[deepeval]',
    evaluation_steps: '[deepeval]',
    reasoning: '[deepeval]',
    explanation: '[deepeval]',
    class_name: 'DeepEvalContextualRelevancy',
    context_required: true,
    backend_type: {
      id: 'bt-2',
      type_name: 'BackendType',
      type_value: 'deepeval',
    },
  } as unknown as MetricDetail;

  beforeEach(() => {
    jest.clearAllMocks();
    mockGetMetric.mockResolvedValue(frameworkMetric);
    mockGetModels.mockResolvedValue({ data: [] });
  });

  it('shows the metric instead of sending the reader away', async () => {
    await renderAndViewMetric();
    expect(screen.getByText('DeepEvalContextualRelevancy')).toBeInTheDocument();
    expect(
      screen.getByText('Input, output and retrieved context')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /About DeepEval metrics/ })
    ).toHaveAttribute('href', 'https://docs.rhesis.ai/docs/metrics/deepeval');
  });

  it('offers no way to edit its definition or duplicate it', async () => {
    await renderAndViewMetric();
    // The target stays editable: it says where the metric is applied, not
    // what it is. Tags are edited in place, with no Edit button.
    expect(screen.getAllByRole('button', { name: /^edit$/i })).toHaveLength(1);
    expect(
      within(targetCard()).getByRole('button', { name: /^edit$/i })
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Tags')).toBeEnabled();
    expect(
      screen.queryByRole('button', { name: /duplicate metric/i })
    ).not.toBeInTheDocument();
  });

  it('sends only the new target when its target changes', async () => {
    mockUpdateMetric.mockResolvedValue({});
    await renderAndViewMetric();

    const card = targetCard();
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^edit$/i }));
    });
    await act(async () => {
      fireEvent.click(
        within(card).getByRole('button', { name: 'The whole conversation' })
      );
    });
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^save$/i }));
    });

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1]).toEqual({
      config: { target: { on: 'conversation' } },
    });
  });

  it('never shows the framework marker as content', async () => {
    await renderAndViewMetric();
    expect(screen.queryByText('[deepeval]')).not.toBeInTheDocument();
  });
});

describe('MetricDetailView — tab panel', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetMetric.mockResolvedValue(mockMetric);
    mockGetModels.mockResolvedValue({ data: [] });
  });

  it('labels the content as the panel the selected tab points at', async () => {
    await act(async () => {
      render(
        <MetricDetailView
          metricId="metric-1"
          tabNav={<div role="tablist" />}
          activeTabIndex={1}
          tabBody={<p>Linked requirements</p>}
        />
      );
    });
    const panel = await screen.findByRole('tabpanel');
    expect(panel).toHaveAttribute('id', 'metric-detail-tabpanel-1');
    expect(panel).toHaveAttribute('aria-labelledby', 'metric-detail-tab-1');
    expect(panel).toHaveTextContent('Linked requirements');
  });
});

describe('MetricDetailView — target', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockGetModels.mockResolvedValue({ data: [] });
    mockUpdateMetric.mockResolvedValue({});
  });

  it("shows the target label and the API's summary, linked to its spans", async () => {
    const target = { on: 'tool_call', name: 'search' };
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      config: { target },
      target_summary: 'each tool call named `search`',
    });
    await renderAndViewMetric();

    expect(screen.getByText('Each tool call (search)')).toBeInTheDocument();
    expect(screen.getByTestId('metric-target-summary')).toHaveTextContent(
      'Judges each tool call named search.'
    );
    const link = screen.getByRole('link', { name: 'Show the spans it judges' });
    const params = new URLSearchParams(
      (link.getAttribute('href') ?? '').split('?')[1]
    );
    expect(JSON.parse(params.get('target') ?? '')).toEqual(target);
  });

  it('shows the target key warnings the metric is read with', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      target_warnings: ['No recent span carries app.tier.'],
    });
    await renderAndViewMetric();

    expect(
      await within(targetCard()).findByText('No recent span carries app.tier.')
    ).toBeInTheDocument();
  });

  it('offers no custom spans when the metric does not take span', async () => {
    await renderAndViewMetric();

    const card = targetCard();
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^edit$/i }));
    });
    expect(
      within(card).queryByRole('button', { name: 'More targets' })
    ).not.toBeInTheDocument();
  });

  it('keeps the fields of a stored target the metric no longer offers', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      // Retrieval is in the registry but not among this metric's targets.
      supported_targets: ['turn', 'tool_call'],
      config: {
        target: {
          on: 'retrieval',
          within: 'kb_agent',
          where: [{ field: 'app.tier', op: '==', value: 'gold' }],
          aggregate: 'any',
        },
      },
    });
    mockUpdateMetric.mockResolvedValue({});
    await renderAndViewMetric();

    const card = targetCard();
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^edit$/i }));
    });
    expect(
      within(card).getByRole('button', { name: 'Retrieval' })
    ).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(within(card).getByTestId('target-refine-toggle'));
    fireEvent.click(
      within(within(card).getByTestId('target-refine-within')).getAllByRole(
        'button'
      )[0]
    );
    fireEvent.change(within(card).getByLabelText('Agent'), {
      target: { value: 'kb_agent_v2' },
    });
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^save$/i }));
    });

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1].config.target).toEqual({
      on: 'retrieval',
      within: 'kb_agent_v2',
      where: [{ field: 'app.tier', op: '==', value: 'gold' }],
      aggregate: 'any',
    });
  });

  it('offers custom spans and sends their conditions', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      supported_targets: ['turn', 'tool_call', 'span'],
    });
    await renderAndViewMetric();

    const card = targetCard();
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^edit$/i }));
    });
    await act(async () => {
      fireEvent.click(
        within(card).getByRole('button', { name: 'More targets' })
      );
    });
    await act(async () => {
      fireEvent.click(
        within(card).getByRole('button', { name: 'Custom spans' })
      );
    });
    // Saving with the empty row names what is missing instead of sending it.
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^save$/i }));
    });
    expect(mockUpdateMetric).not.toHaveBeenCalled();
    expect(within(card).getByRole('alert')).toHaveTextContent(
      'Finish or remove the incomplete conditions.'
    );

    const row = within(card).getByRole('group', { name: 'Condition 1' });
    fireEvent.change(within(row).getByLabelText('Condition 1 field'), {
      target: { value: 'app.tier' },
    });
    fireEvent.change(within(row).getByLabelText('Condition 1 value'), {
      target: { value: 'gold' },
    });
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^save$/i }));
    });

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1]).toEqual({
      config: {
        target: {
          on: 'span',
          where: [{ field: 'app.tier', op: '==', value: 'gold' }],
        },
      },
    });
  });

  it('never shows the raw target value while the labels load', async () => {
    mockTargetsPending = true;
    try {
      mockGetMetric.mockResolvedValue({
        ...mockMetric,
        config: { target: { on: 'tool_call' } },
      });
      await renderAndViewMetric();

      expect(screen.getByLabelText('Loading target')).toBeInTheDocument();
      expect(screen.queryByText('tool_call')).not.toBeInTheDocument();
    } finally {
      mockTargetsPending = false;
    }
  });

  it('offers only the supported targets and keeps other config keys on save', async () => {
    mockGetMetric.mockResolvedValue({
      ...mockMetric,
      config: {
        match: 'exact',
        target: { on: 'turn', aggregate: 'all' },
      },
    });
    await renderAndViewMetric();

    const card = targetCard();
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^edit$/i }));
    });

    await act(async () => {
      fireEvent.click(
        within(card).getByRole('button', { name: 'A step inside your agent' })
      );
    });
    expect(
      within(card).getByRole('button', { name: 'Tool call' })
    ).toHaveAttribute('aria-pressed', 'true');
    expect(
      within(card).queryByRole('button', { name: 'Retrieval' })
    ).not.toBeInTheDocument();
    fireEvent.change(within(card).getByLabelText('Which one?'), {
      target: { value: 'search' },
    });
    fireEvent.keyDown(
      within(card).getByRole('combobox', { name: 'Which one?' }),
      {
        key: 'Enter',
      }
    );
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^save$/i }));
    });

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1]).toEqual({
      config: {
        match: 'exact',
        target: { on: 'tool_call', name: 'search' },
      },
    });
  });
});

describe('MetricDetailView — rule', () => {
  const ruleMetric = {
    ...mockMetric,
    evaluation_prompt: 'duration_ms <= 5000',
    evaluation_steps: '',
    reasoning: '',
    min_score: 0,
    max_score: 1,
    threshold: 1,
    class_name: 'FieldRule',
    metric_type: { id: 'mt-rule', type_name: 'MetricType', type_value: 'rule' },
    config: {
      field: 'duration_ms',
      op: '<=',
      value: 5000,
      target: { on: 'tool_call', name: 'search' },
    },
    supported_targets: ['turn', 'conversation', 'tool_call'],
    model_id: undefined,
  } as unknown as MetricDetail;

  beforeEach(() => {
    jest.clearAllMocks();
    mockGetMetric.mockResolvedValue(ruleMetric);
    mockGetModels.mockResolvedValue({ data: [] });
    mockUpdateMetric.mockResolvedValue({});
  });

  function ruleCard(): HTMLElement {
    const card = screen
      .getByText('Evaluation Process')
      .closest('.MuiPaper-root');
    if (!card) throw new Error('Evaluation Process card not found');
    return card as HTMLElement;
  }

  it('shows the rule instead of a prompt, steps and score settings', async () => {
    await renderAndViewMetric();

    expect(within(ruleCard()).getByText('duration_ms <= 5000')).toBeVisible();
    expect(within(ruleCard()).getByText('Field rule')).toBeVisible();
    expect(screen.queryByText('Evaluation Prompt')).not.toBeInTheDocument();
    expect(screen.queryByText('Result Configuration')).not.toBeInTheDocument();
  });

  it('saves the rule settings and keeps the target', async () => {
    await renderAndViewMetric();
    const card = ruleCard();

    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^edit$/i }));
    });
    fireEvent.change(within(card).getByLabelText('Value'), {
      target: { value: '3000' },
    });
    await act(async () => {
      fireEvent.click(within(card).getByRole('button', { name: /^save$/i }));
    });

    await waitFor(() => expect(mockUpdateMetric).toHaveBeenCalled());
    expect(mockUpdateMetric.mock.calls[0][1]).toEqual({
      evaluation_prompt: 'duration_ms <= 3000',
      config: {
        field: 'duration_ms',
        op: '<=',
        value: 3000,
        target: { on: 'tool_call', name: 'search' },
      },
    });
  });

  it('duplicates a rule as the same rule class with its settings', async () => {
    mockCreateMetric.mockResolvedValue({ id: 'metric-2' });
    await renderAndViewMetric();

    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: /duplicate metric/i })
      );
    });

    await waitFor(() => expect(mockCreateMetric).toHaveBeenCalled());
    expect(mockCreateMetric.mock.calls[0][0]).toMatchObject({
      class_name: 'FieldRule',
      metric_type_id: 'mt-rule',
      config: {
        field: 'duration_ms',
        op: '<=',
        value: 5000,
        target: { on: 'tool_call', name: 'search' },
      },
    });
  });

  it('says why a copy could not be made', async () => {
    mockCreateMetric.mockRejectedValue(new Error('The code looks unsafe'));
    await renderAndViewMetric();

    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: /duplicate metric/i })
      );
    });

    await waitFor(() =>
      expect(mockNotify).toHaveBeenCalledWith(
        expect.stringContaining('The code looks unsafe'),
        expect.objectContaining({ severity: 'error' })
      )
    );
  });
});
