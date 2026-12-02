import React from 'react';
import { act, render, screen, fireEvent, within } from '@/test-utils';
import '@testing-library/jest-dom';

import MetricTargetBuilder from '../MetricTargetBuilder';
import { draftFromTarget, type TargetDraft } from '@/utils/metric-target-draft';
import type {
  MetricEstimateSubject,
  MetricTarget,
  MetricTargetChoice,
  MetricTargetPreview,
  TargetAvailabilityReport,
} from '@/utils/api-client/interfaces/metric';
import type { SpanAttributeCatalogue } from '@/utils/api-client/interfaces/telemetry';

const mockChoices: MetricTargetChoice[] = [
  {
    on: 'turn',
    label: 'Each turn',
    description: 'Each exchange.',
    per_span: false,
  },
  {
    on: 'run',
    label: 'The whole run',
    description: 'The trace.',
    per_span: false,
  },
  {
    on: 'tool_call',
    label: 'Each tool call',
    description: 'Every tool call.',
    per_span: true,
    span_kind: 'tool.invoke',
  },
];

jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetOptions: () => ({
    data: {
      targets: mockChoices,
      operators: [
        { op: '==', takes_value: true, value_type: 'text' },
        { op: '<', takes_value: true, value_type: 'number' },
        { op: 'in', takes_value: true, value_type: 'list' },
        { op: 'matches', takes_value: true, value_type: 'pattern' },
        { op: 'exists', takes_value: false, value_type: 'none' },
      ],
      special_fields: [
        { field: 'kind', label: 'Kind' },
        { field: 'duration_ms', label: 'Duration (ms)' },
      ],
      readers: [
        { reader: 'input', label: 'Its own input' },
        { reader: 'conversation.output', label: "The turn's output" },
      ],
      event_prefix: 'event:',
    },
  }),
}));

const mockCatalogue: SpanAttributeCatalogue = {
  sampled_spans: 10,
  since: '2026-11-20T00:00:00Z',
  kinds: {
    'tool.invoke': {
      spans: 10,
      attributes: [
        {
          key: 'app.customer_tier',
          coverage: 0.92,
          type: 'string',
          top_values: [
            { value: 'gold', count: 6, truncated: false },
            { value: 'a long cut valu…', count: 2, truncated: true },
          ],
          distinct: 3,
          unique: false,
        },
        {
          key: 'ai.tool.call.id',
          coverage: 1,
          type: 'string',
          top_values: [],
          distinct: 10,
          unique: true,
        },
      ],
    },
  },
};

let mockPreviewResult: {
  data?: MetricTargetPreview;
  targetStale: boolean;
  estimateStale: boolean;
  isFetching: boolean;
  isLoading: boolean;
  error: Error | null;
};
let mockAvailabilityResult: {
  data?: TargetAvailabilityReport;
  pending: boolean;
  isFetching: boolean;
  isPlaceholderData?: boolean;
  error: Error | null;
} = { data: undefined, pending: false, isFetching: false, error: null };
const mockPreviewArgs = jest.fn();
const mockPreviewOptions = jest.fn();
jest.mock('@/hooks/useMetricTargetBuilder', () => ({
  TARGET_PREVIEW_TRACES: 50,
  TARGET_AVAILABILITY_DAYS: 7,
  useTargetAvailability: () => mockAvailabilityResult,
  useSpanAttributeCatalogue: () => ({ data: mockCatalogue }),
  useMetricTargetPreview: (
    projectId: string,
    target: unknown,
    options: unknown
  ) => {
    mockPreviewArgs(projectId, target);
    mockPreviewOptions(options);
    return mockPreviewResult;
  },
}));
const mockEndpointReport = jest.fn();
jest.mock('@/hooks/useEndpointReport', () => ({
  useEndpointReport: (id: string, days: number, enabled: boolean) => {
    mockEndpointReport(id, days, enabled);
    return {
      data: {
        kinds: [
          {
            kind: 'agent.invoke',
            names: [{ name: 'trip_coordinator', count: 141 }],
          },
        ],
      },
    };
  },
}));

let mockProjectId: string | null = 'project-1';
jest.mock('@/contexts/ActiveProjectContext', () => ({
  useActiveProject: () => ({
    activeProject: mockProjectId ? { id: mockProjectId } : null,
  }),
}));
jest.mock('@/utils/active-project', () => ({
  readActiveProjectId: () => null,
}));

const mockAnnounce = jest.fn();
jest.mock('@/components/common/LiveAnnouncer', () => ({
  useAnnounce: () => mockAnnounce,
}));

const PREVIEW: MetricTargetPreview = {
  traces: 50,
  matching_traces: 27,
  units: 38,
  not_applicable_traces: 23,
  samples: [
    {
      trace_id: 't1',
      span_id: 's1',
      name: 'issue_refund',
      input: '{"order_id": "ORD-1"}',
      output: '{"status": "refunded"}',
      duration_ms: 412,
      status: 'ok',
    },
  ],
  target_summary: 'each tool call named `issue_refund`',
};

function settled(data?: MetricTargetPreview) {
  mockPreviewResult = {
    data,
    targetStale: false,
    estimateStale: false,
    isFetching: false,
    isLoading: false,
    error: null,
  };
}

/** The builder with its own state, as the section and the form hold it. */
function Harness({
  initial,
  saved,
  savedSummary,
  estimateFor,
}: {
  initial: MetricTarget | null;
  saved?: MetricTarget | null;
  savedSummary?: string | null;
  estimateFor?: MetricEstimateSubject;
}) {
  const [draft, setDraft] = React.useState<TargetDraft>(() =>
    draftFromTarget(initial, 'turn')
  );
  return (
    <MetricTargetBuilder
      choices={[
        ...mockChoices,
        {
          on: 'span',
          label: 'Custom spans',
          description: 'Spans by conditions.',
          per_span: true,
        },
      ]}
      value={draft}
      onChange={setDraft}
      savedTarget={saved}
      savedSummary={savedSummary}
      estimateFor={estimateFor}
    />
  );
}

beforeEach(() => {
  jest.clearAllMocks();
  settled(PREVIEW);
});

describe('MetricTargetBuilder', () => {
  it('offers the presets and custom spans as one radio group', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    const group = screen.getByRole('radiogroup', { name: 'Start from' });
    expect(
      within(group)
        .getAllByRole('radio')
        .map(r => r.textContent)
    ).toEqual(['Each turn', 'The whole run', 'Each tool call', 'Custom spans']);
    expect(
      within(group).getByRole('radio', { name: 'Each turn' })
    ).toHaveAttribute('aria-checked', 'true');
  });

  it('shows the saved summary while the draft is the stored target', () => {
    settled(undefined);
    render(
      <Harness
        initial={{ on: 'turn' }}
        saved={{ on: 'turn' }}
        savedSummary="each turn"
      />
    );
    expect(screen.getByTestId('target-summary')).toHaveTextContent(
      'Judges each turn.'
    );
  });

  it("shows the preview's summary for an edited draft", () => {
    render(
      <Harness
        initial={{ on: 'tool_call', name: 'issue_refund' }}
        saved={{ on: 'turn' }}
        savedSummary="each turn"
      />
    );
    const summary = screen.getByTestId('target-summary');
    expect(summary).toHaveTextContent(
      'Judges each tool call named issue_refund.'
    );
    expect(summary.querySelector('code')).toHaveTextContent('issue_refund');
  });

  it('previews only a complete draft', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    fireEvent.click(screen.getByRole('radio', { name: 'Custom spans' }));
    // The new empty condition row makes the draft incomplete.
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', null);
    expect(screen.getByTestId('target-preview')).toHaveTextContent(
      'The preview runs once the target is complete.'
    );
  });

  it('asks a per-span preset for a name and an agent, and custom spans only for an agent', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(screen.getByLabelText('Name')).toBeInTheDocument();
    expect(screen.getByLabelText('Inside agent')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: 'Custom spans' }));
    expect(screen.queryByLabelText('Name')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Inside agent')).toBeInTheDocument();
  });

  it('starts custom spans from the preset kind it came from', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    fireEvent.click(screen.getByRole('radio', { name: 'Custom spans' }));
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'span',
      where: [{ field: 'kind', op: '==', value: 'tool.invoke' }],
    });
  });

  it('offers read and the pass rule only for targets with several units', () => {
    const { unmount } = render(<Harness initial={{ on: 'run' }} />);
    expect(
      screen.queryByLabelText('The metric reads as input')
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('group', { name: 'Pass rule' })
    ).not.toBeInTheDocument();
    unmount();

    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(
      screen.getByLabelText('The metric reads as input')
    ).toBeInTheDocument();
    expect(screen.getByLabelText('And as output')).toBeInTheDocument();
    expect(
      screen.getByRole('group', { name: 'Pass rule' })
    ).toBeInTheDocument();
  });

  it('sends read and a share pass rule', () => {
    render(
      <Harness
        initial={{ on: 'tool_call', aggregate: 'share', min_share: 0.9 }}
      />
    );
    expect(
      screen.getByLabelText('Share that must pass, in percent')
    ).toHaveValue('90');
    fireEvent.change(screen.getByLabelText('The metric reads as input'), {
      target: { value: 'ai.tool.arguments' },
    });
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'tool_call',
      read: { input: 'ai.tool.arguments' },
      aggregate: 'share',
      min_share: 0.9,
    });
  });

  it("offers the API's readers, then the kind's keys, for read", () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    const input = screen.getByLabelText('The metric reads as input');
    fireEvent.mouseDown(input);
    fireEvent.keyDown(input, { key: 'ArrowDown' });

    const options = within(screen.getByRole('listbox'))
      .getAllByRole('option')
      .map(o => o.textContent);
    expect(options).toEqual([
      'inputIts own input',
      "conversation.outputThe turn's output",
      'ai.tool.call.id',
      'app.customer_tier',
    ]);
    expect(
      screen.getByText(/or event:<name> for an event/)
    ).toBeInTheDocument();
  });

  it('adds and removes condition rows by name', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));
    expect(screen.getAllByTestId('target-condition-row')).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'Remove condition 1' }));
    expect(screen.getAllByTestId('target-condition-row')).toHaveLength(1);
  });

  it('moves focus to the next row, the previous row, then Add condition, after a removal', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    const add = screen.getByRole('button', { name: 'Add condition' });
    fireEvent.click(add);
    fireEvent.click(add);
    fireEvent.click(add);
    const removeButtons = () =>
      screen.getAllByRole('button', { name: /^Remove condition/ });

    // The middle row goes: the next row (now second) takes focus.
    const next = removeButtons()[2];
    fireEvent.click(removeButtons()[1]);
    expect(next).toHaveFocus();

    // The last row goes: the previous one takes focus.
    const previous = removeButtons()[0];
    fireEvent.click(removeButtons()[1]);
    expect(previous).toHaveFocus();

    // The only row goes: Add condition takes focus.
    fireEvent.click(removeButtons()[0]);
    expect(screen.getByRole('button', { name: 'Add condition' })).toHaveFocus();
  });

  it('moves through the targets with the arrow keys, one tab stop for the group', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    const radio = (name: string) => screen.getByRole('radio', { name });
    expect(radio('Each turn')).toHaveAttribute('tabindex', '0');
    expect(radio('The whole run')).toHaveAttribute('tabindex', '-1');

    fireEvent.keyDown(radio('Each turn'), { key: 'ArrowRight' });
    expect(radio('The whole run')).toHaveAttribute('aria-checked', 'true');
    expect(radio('The whole run')).toHaveFocus();
    expect(radio('The whole run')).toHaveAttribute('tabindex', '0');
    expect(radio('Each turn')).toHaveAttribute('tabindex', '-1');

    fireEvent.keyDown(radio('The whole run'), { key: 'End' });
    expect(radio('Custom spans')).toHaveAttribute('aria-checked', 'true');
    fireEvent.keyDown(radio('Custom spans'), { key: 'ArrowRight' });
    expect(radio('Each turn')).toHaveAttribute('aria-checked', 'true');
    fireEvent.keyDown(radio('Each turn'), { key: 'ArrowLeft' });
    expect(radio('Custom spans')).toHaveFocus();
  });

  it('can save after custom spans left an empty row and the whole run was chosen', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    fireEvent.click(screen.getByRole('radio', { name: 'Custom spans' }));
    expect(screen.getAllByTestId('target-condition-row')).toHaveLength(1);
    fireEvent.click(screen.getByRole('radio', { name: 'The whole run' }));
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'run',
    });
    expect(screen.getByTestId('target-preview')).not.toHaveTextContent(
      'once the target is complete'
    );
  });

  it('marks only the share field when the share is wrong', () => {
    render(
      <Harness
        initial={{
          on: 'tool_call',
          aggregate: 'share',
          min_share: 0.9,
          where: [{ field: 'app.tier', op: '==', value: 'gold' }],
        }}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));
    const share = screen.getByLabelText('Share that must pass, in percent');
    expect(share).not.toHaveAttribute('aria-invalid', 'true');
    fireEvent.change(share, { target: { value: '0' } });
    expect(share).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByText(/percentage above 0/)).toBeInTheDocument();
  });
});

describe('MetricTargetBuilder without a project', () => {
  afterEach(() => {
    mockProjectId = 'project-1';
  });

  it('promises no preview', () => {
    mockProjectId = null;
    settled(undefined);
    render(<Harness initial={{ on: 'tool_call', name: 'x' }} />);
    expect(screen.getByTestId('target-preview')).toHaveTextContent(
      'No project is selected, so there are no traces to preview.'
    );
    expect(screen.getByTestId('target-summary')).toHaveTextContent(
      'The summary appears once the metric is saved.'
    );
    expect(screen.getByTestId('target-summary')).not.toHaveTextContent(
      'with the preview'
    );
  });
});

describe('MetricTargetBuilder preview', () => {
  it('shows the counts and the samples, and announces them politely once', () => {
    const { rerender } = render(<Harness initial={{ on: 'tool_call' }} />);
    const panel = screen.getByTestId('target-preview');
    expect(panel).toHaveTextContent('38spans in 27 traces');
    expect(panel).toHaveTextContent(
      "23 traces have no matching span; they'll be skipped."
    );
    expect(
      within(panel).getByRole('list', { name: 'Examples' })
    ).toHaveTextContent('issue_refund');
    expect(mockAnnounce).toHaveBeenCalledWith(
      "Preview: 38 spans in 27 traces. 23 traces have no matching span; they'll be skipped."
    );
    rerender(<Harness initial={{ on: 'tool_call' }} />);
    expect(mockAnnounce).toHaveBeenCalledTimes(1);

    // An edit that ends with the same counts is announced again.
    mockPreviewResult = { ...mockPreviewResult, targetStale: true };
    fireEvent.change(screen.getByLabelText('Inside agent'), {
      target: { value: 'billing_agent' },
    });
    settled(PREVIEW);
    fireEvent.change(screen.getByLabelText('Inside agent'), {
      target: { value: 'billing_agent ' },
    });
    expect(mockAnnounce).toHaveBeenCalledTimes(2);
  });

  it('says when there are no traces yet', () => {
    settled({
      ...PREVIEW,
      traces: 0,
      matching_traces: 0,
      units: 0,
      not_applicable_traces: 0,
      samples: [],
    });
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(screen.getByTestId('target-preview-no-traces')).toHaveTextContent(
      'No traces yet'
    );
  });

  it('says what the endpoint must report when nothing matches', () => {
    settled({
      ...PREVIEW,
      matching_traces: 0,
      units: 0,
      not_applicable_traces: 50,
      samples: [],
    });
    render(<Harness initial={{ on: 'tool_call', name: 'issue_refund' }} />);
    expect(screen.getByTestId('target-preview-no-match')).toHaveTextContent(
      'Nothing matches in the last 50 traces' +
        'Every one would be not applicable. For this metric to run, the endpoint must report each tool call named issue_refund in its traces.'
    );
  });

  it("shows the API's refusal of a bad target", () => {
    mockPreviewResult = {
      ...mockPreviewResult,
      data: undefined,
      error: new Error('API error: 422 - Invalid target: bad pattern'),
    };
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(screen.getByTestId('target-preview-error')).toHaveTextContent(
      'Invalid target: bad pattern'
    );
  });
});

describe('MetricTargetBuilder estimate and endpoints', () => {
  const ESTIMATE = {
    judged_units_per_trace: 2.6,
    model_calls_per_unit: 1,
    model_calls_per_trace: 2.6,
    input_tokens_per_call: 1830,
    output_tokens_per_call: 300,
    model: 'openai/gpt-4o-mini',
    cost_usd_per_trace: 0.0021,
    cost_usd_per_1000_traces: 2.1,
    capped_traces: 0,
    sampled_units: 5,
    not_applicable_units: 0,
    failed_units: 0,
  };

  it('asks for the estimate with the preview, and shows it below', () => {
    settled({ ...PREVIEW, estimate: ESTIMATE });
    render(
      <Harness
        initial={{ on: 'tool_call' }}
        estimateFor={{ metric_id: 'metric-1' }}
      />
    );
    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ subject: { metric_id: 'metric-1' } })
    );
    const panel = screen.getByTestId('target-estimate');
    expect(panel).toHaveTextContent('2.6model calls per trace');
    expect(panel).toHaveTextContent('$2.10per 1,000 traces');
  });

  it("never shows another target's estimate beside this one's preview", () => {
    mockPreviewResult = {
      data: { ...PREVIEW, estimate: ESTIMATE },
      targetStale: true,
      estimateStale: true,
      isFetching: true,
      isLoading: false,
      error: null,
    };
    render(
      <Harness
        initial={{ on: 'tool_call' }}
        estimateFor={{ metric_id: 'metric-1' }}
      />
    );
    const panel = screen.getByTestId('target-estimate');
    expect(panel).not.toHaveTextContent('$2.10');
    expect(panel).toHaveTextContent('Working out the estimate');
  });

  it('shows no estimate without a metric', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(screen.queryByTestId('target-estimate')).not.toBeInTheDocument();
  });

  it('lists which endpoints report the target', () => {
    mockAvailabilityResult = {
      data: {
        since: '2026-11-24T00:00:00Z',
        endpoints: [
          {
            endpoint_id: 'ep-1',
            name: 'Support API',
            availability: 'seen',
            traces: 30,
            recent_traces: 42,
          },
        ],
        more_endpoints: false,
        partial: false,
      },
      pending: false,
      isFetching: false,
      error: null,
    };
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(screen.getByTestId('target-availability')).toHaveTextContent(
      'Support APISeen in 30 of 42 recent traces'
    );
  });
});

describe('MetricTargetBuilder conditions', () => {
  function row() {
    return screen.getByRole('group', { name: 'Condition 1' });
  }

  it('lists special fields and catalogue keys by kind, without unique keys', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));
    const field = within(row()).getByLabelText('Field');
    fireEvent.mouseDown(field);
    fireEvent.keyDown(field, { key: 'ArrowDown' });

    const listbox = screen.getByRole('listbox');
    expect(listbox).toHaveTextContent('Any span');
    expect(listbox).toHaveTextContent('Duration (ms)');
    expect(listbox).toHaveTextContent('Each tool call (tool.invoke)');
    expect(listbox).toHaveTextContent('app.customer_tier');
    expect(listbox).toHaveTextContent('on 92%: gold');
    expect(listbox).not.toHaveTextContent('ai.tool.call.id');
  });

  it('takes operators from the API and fits the value input to them', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));

    fireEvent.mouseDown(within(row()).getByLabelText('Operator'));
    const options = within(screen.getByRole('listbox'))
      .getAllByRole('option')
      .map(o => o.textContent);
    expect(options).toEqual([
      'is',
      'is under',
      'is any of',
      'matches pattern',
      'is set',
    ]);
    fireEvent.click(screen.getByRole('option', { name: 'is under' }));
    expect(within(row()).getByLabelText('Number')).toBeInTheDocument();

    fireEvent.mouseDown(within(row()).getByLabelText('Operator'));
    fireEvent.click(screen.getByRole('option', { name: 'is set' }));
    expect(
      within(row()).queryByLabelText(/Value|Number/)
    ).not.toBeInTheDocument();
  });

  it('suggests top values but never a truncated one', () => {
    render(
      <Harness
        initial={{
          on: 'tool_call',
          where: [{ field: 'app.customer_tier', op: '==', value: 'g' }],
        }}
      />
    );
    const value = within(row()).getByLabelText('Value');
    fireEvent.change(value, { target: { value: '' } });
    fireEvent.mouseDown(value);
    fireEvent.keyDown(value, { key: 'ArrowDown' });

    const options = within(screen.getByRole('listbox'))
      .getAllByRole('option')
      .map(o => o.textContent);
    expect(options).toEqual(['gold']);
  });

  it('switches a filled row from "is" to "is any of" and back without breaking', () => {
    render(
      <Harness
        initial={{
          on: 'tool_call',
          where: [{ field: 'ai.tool.name', op: '==', value: 'issue_refund' }],
        }}
      />
    );

    fireEvent.mouseDown(within(row()).getByLabelText('Operator'));
    fireEvent.click(screen.getByRole('option', { name: 'is any of' }));
    expect(within(row()).getByLabelText('Values')).toBeInTheDocument();
    expect(within(row()).getByText('issue_refund')).toBeInTheDocument();

    fireEvent.mouseDown(within(row()).getByLabelText('Operator'));
    fireEvent.click(screen.getByRole('option', { name: 'is' }));
    expect(within(row()).getByLabelText('Value')).toHaveValue('issue_refund');
  });
});

describe('MetricTargetBuilder start from', () => {
  it('says what a switch removed and why, and undoes it', () => {
    render(
      <Harness
        initial={{
          on: 'tool_call',
          name: 'issue_refund',
          where: [{ field: 'app.customer_tier', op: '==', value: 'gold' }],
        }}
      />
    );
    fireEvent.click(screen.getByRole('radio', { name: /The whole run/ }));

    const note = screen.getByTestId('target-switch-note');
    expect(note).toHaveTextContent('Condition "app.customer_tier is gold"');
    expect(note).toHaveTextContent('Name "issue_refund"');
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'run',
    });

    fireEvent.click(within(note).getByRole('button', { name: 'Undo' }));
    expect(screen.queryByTestId('target-switch-note')).not.toBeInTheDocument();
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'tool_call',
      name: 'issue_refund',
      where: [{ field: 'app.customer_tier', op: '==', value: 'gold' }],
    });
  });

  it('announces the removal and returns focus to the chosen target on Undo', () => {
    jest.useFakeTimers();
    render(<Harness initial={{ on: 'tool_call', name: 'issue_refund' }} />);
    fireEvent.click(screen.getByRole('radio', { name: /The whole run/ }));
    expect(mockAnnounce).toHaveBeenCalledWith(
      expect.stringContaining('Name "issue_refund"')
    );

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    act(() => {
      jest.runOnlyPendingTimers();
    });
    expect(screen.getByRole('radio', { name: /Each tool call/ })).toHaveFocus();
    jest.useRealTimers();
  });

  it('drops the Undo once anything else is edited, so no edit is lost', () => {
    render(
      <Harness
        initial={{
          on: 'span',
          where: [
            { field: 'kind', op: '==', value: 'retrieval' },
            { field: 'name', op: '==', value: 'x' },
          ],
        }}
      />
    );
    fireEvent.click(screen.getByRole('radio', { name: /Each tool call/ }));
    expect(screen.getByTestId('target-switch-note')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Name'), {
      target: { value: 'issue_refund' },
    });
    expect(screen.queryByTestId('target-switch-note')).not.toBeInTheDocument();
  });

  it("marks the condition the API refused, with the API's words", () => {
    const onTargetErrorChange = jest.fn();
    mockPreviewResult = {
      ...mockPreviewResult,
      data: undefined,
      error: new Error(
        'API error: 422 - Invalid target: Condition 1: The regular expression uses \\d; write [0-9] instead'
      ),
    };
    function Refused() {
      const [draft, setDraft] = React.useState<TargetDraft>(() =>
        draftFromTarget(
          {
            on: 'turn',
            where: [{ field: 'name', op: 'matches', value: '\\d{6}' }],
          },
          'turn'
        )
      );
      return (
        <MetricTargetBuilder
          choices={mockChoices}
          value={draft}
          onChange={setDraft}
          onTargetErrorChange={onTargetErrorChange}
        />
      );
    }
    render(<Refused />);

    const row = screen.getByRole('group', { name: 'Condition 1' });
    expect(within(row).getByTestId('target-condition-error')).toHaveTextContent(
      'The regular expression uses \\d; write [0-9] instead'
    );
    expect(row).toHaveAccessibleDescription(
      'The regular expression uses \\d; write [0-9] instead'
    );
    expect(onTargetErrorChange).toHaveBeenLastCalledWith({
      condition: 1,
      message: 'The regular expression uses \\d; write [0-9] instead',
    });
  });
});

describe('MetricTargetBuilder preview per endpoint', () => {
  function endpoints(travel: number, support: number) {
    mockAvailabilityResult = {
      data: {
        since: '2026-11-24T00:00:00Z',
        endpoints: [
          {
            endpoint_id: 'support',
            name: 'Support REST',
            availability: 'seen',
            traces: support,
            recent_traces: 50,
          },
          {
            endpoint_id: 'travel',
            name: 'Travel agent',
            availability: 'seen',
            traces: travel,
            recent_traces: 50,
          },
        ],
        more_endpoints: false,
        partial: false,
      },
      pending: false,
      isFetching: false,
      isPlaceholderData: false,
      error: null,
    };
  }

  afterEach(() => {
    mockAvailabilityResult = {
      data: undefined,
      pending: false,
      isFetching: false,
      error: null,
    };
  });

  it('reads the endpoint with the most matching traces, and lets another be chosen', () => {
    endpoints(41, 3);
    render(<Harness initial={{ on: 'tool_call' }} />);

    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ endpointId: 'travel', ready: true })
    );
    expect(screen.getByTestId('target-preview')).toHaveTextContent(
      'The last 50 traces of Travel agent'
    );

    fireEvent.mouseDown(screen.getByLabelText('Traces from'));
    fireEvent.click(screen.getByRole('option', { name: 'All endpoints' }));
    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ endpointId: null, ready: true })
    );
  });

  it('reads the whole project when no endpoint holds a match', () => {
    endpoints(0, 0);
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ endpointId: null, ready: true })
    );
  });

  it('holds the preview until the endpoints are read', () => {
    mockAvailabilityResult = {
      data: undefined,
      pending: true,
      isFetching: false,
      error: null,
    };
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ ready: false })
    );
  });

  it('keeps reading the last endpoint while a changed target is checked', () => {
    endpoints(41, 3);
    const { rerender } = render(<Harness initial={{ on: 'tool_call' }} />);
    mockAvailabilityResult = { ...mockAvailabilityResult, pending: true };
    rerender(<Harness initial={{ on: 'tool_call' }} />);

    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ endpointId: 'travel', ready: true })
    );
  });

  it("offers the endpoint's agents for Inside agent once the list opens", () => {
    endpoints(41, 3);
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(mockEndpointReport).toHaveBeenLastCalledWith('travel', 7, false);

    const field = screen.getByLabelText('Inside agent');
    fireEvent.mouseDown(field);
    fireEvent.keyDown(field, { key: 'ArrowDown' });

    expect(mockEndpointReport).toHaveBeenLastCalledWith('travel', 7, true);
    expect(
      screen.getByRole('option', { name: 'trip_coordinator' })
    ).toBeInTheDocument();
  });
});
