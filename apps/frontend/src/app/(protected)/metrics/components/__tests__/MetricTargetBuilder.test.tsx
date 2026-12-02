import React from 'react';
import { act, render, screen, fireEvent, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';

import MetricTargetBuilder from '../MetricTargetBuilder';
import { draftFromTarget, type TargetDraft } from '@/utils/metric-target-draft';
import { SPAN_TARGET_CHOICE } from '@/utils/metric-targets';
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
    noun: 'turn',
    noun_plural: 'turns',
  },
  {
    on: 'conversation',
    label: 'The conversation',
    description: 'The whole conversation.',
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
    noun: 'tool call',
    noun_plural: 'tool calls',
  },
  {
    on: 'retrieval',
    label: 'Each retrieval',
    description: 'Every retrieval.',
    per_span: true,
    span_kind: 'retrieval',
    noun: 'retrieval',
    noun_plural: 'retrievals',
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
          key: 'ai.tool.name',
          coverage: 1,
          type: 'string',
          top_values: [
            { value: 'issue_refund', count: 4, truncated: false },
            { value: 'lookup_order', count: 3, truncated: false },
          ],
          distinct: 2,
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
  pass_rule_summary: 'All tool calls must pass.',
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
      choices={[...mockChoices, SPAN_TARGET_CHOICE]}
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

const segment = (name: string | RegExp) => screen.getByRole('button', { name });
const openRefine = () =>
  fireEvent.click(screen.getByTestId('target-refine-toggle'));
const openRow = (testId: string) =>
  fireEvent.click(within(screen.getByTestId(testId)).getAllByRole('button')[0]);
const openMatches = () =>
  fireEvent.click(screen.getByTestId('target-matches-toggle'));

describe('MetricTargetBuilder', () => {
  it('asks what to judge with one segmented control, the step standing for every preset', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    const group = screen.getByRole('group', {
      name: 'What should this metric judge?',
    });
    expect(
      within(group)
        .getAllByRole('button')
        .map(b => b.textContent)
    ).toEqual([
      'Each turn',
      'The whole conversation',
      'A step inside your agent',
    ]);
    expect(segment('Each turn')).toHaveAttribute('aria-pressed', 'true');
  });

  it('adds the whole run and custom spans as segments under More targets', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    const more = screen.getByRole('button', { name: 'More targets' });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(more);
    expect(segment('The whole run')).toBeInTheDocument();
    fireEvent.click(segment('Custom spans'));
    expect(segment('Custom spans')).toHaveAttribute('aria-pressed', 'true');
    // Chosen, an extra target can't fold away, so the button goes.
    expect(
      screen.queryByRole('button', { name: /targets$/ })
    ).not.toBeInTheDocument();
  });

  it('picks a step as a tool call first, then asks its kind and which one', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    fireEvent.click(segment('A step inside your agent'));
    const kinds = screen.getByRole('group', { name: 'Kind of step' });
    expect(
      within(kinds)
        .getAllByRole('button')
        .map(b => b.textContent)
    ).toEqual(['Tool call', 'Retrieval']);
    expect(
      within(kinds).getByRole('button', { name: 'Tool call' })
    ).toHaveAttribute('aria-pressed', 'true');
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'tool_call',
    });

    const which = screen.getByLabelText('Which one?');
    expect(which).toHaveAttribute('placeholder', 'Any tool call');
    fireEvent.mouseDown(which);
    fireEvent.keyDown(which, { key: 'ArrowDown' });
    expect(
      within(screen.getByRole('listbox'))
        .getAllByRole('option')
        .map(o => o.textContent)
    ).toEqual([
      'issue_refund4 recent tool calls',
      'lookup_order3 recent tool calls',
    ]);
    fireEvent.click(screen.getByRole('option', { name: /issue_refund/ }));
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'tool_call',
      name: 'issue_refund',
    });
  });

  it('says names come once traces with the kind arrive, when there are none', () => {
    render(<Harness initial={{ on: 'retrieval' }} />);
    expect(screen.getByLabelText('Which one?')).toHaveAttribute(
      'placeholder',
      'Any retrieval'
    );
    expect(
      screen.getByText('Names appear here once traces with retrievals arrive.')
    ).toBeInTheDocument();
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

  it("states the preview's summary and its pass rule once", () => {
    settled({
      ...PREVIEW,
      pass_rule_summary: 'At least 90% of tool calls must pass.',
    });
    render(
      <Harness
        initial={{
          on: 'tool_call',
          name: 'issue_refund',
          aggregate: 'share',
          min_share: 0.9,
        }}
        saved={{ on: 'turn' }}
        savedSummary="each turn"
      />
    );
    const summary = screen.getByTestId('target-summary');
    expect(summary).toHaveTextContent(
      'Judges each tool call named issue_refund. At least 90% of tool calls must pass.'
    );
    expect(summary.textContent?.match(/must pass/g)).toHaveLength(1);
    expect(summary.querySelector('code')).toHaveTextContent('issue_refund');
    expect(summary).toHaveTextContent(
      'A trace where it picks nothing is not applicable.'
    );
  });

  it('previews only a complete draft', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'More targets' }));
    fireEvent.click(segment('Custom spans'));
    // The new empty condition row makes the draft incomplete.
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', null);
    openMatches();
    expect(screen.getByTestId('target-preview')).toHaveTextContent(
      'The preview runs once the target is complete.'
    );
  });

  it('keeps custom spans conditions open under the choice, outside Refine', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(
      screen.queryByTestId('target-custom-conditions')
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'More targets' }));
    fireEvent.click(segment('Custom spans'));
    const custom = screen.getByTestId('target-custom-conditions');
    expect(within(custom).getAllByTestId('target-condition-row')).toHaveLength(
      1
    );
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'span',
      where: [{ field: 'kind', op: '==', value: 'tool.invoke' }],
    });
    openRefine();
    expect(screen.queryByTestId('target-refine-where')).not.toBeInTheDocument();
    expect(screen.getByTestId('target-refine-within')).toBeInTheDocument();
  });

  it('offers Refine only for targets with several units', () => {
    const { unmount } = render(<Harness initial={{ on: 'conversation' }} />);
    expect(
      screen.queryByTestId('target-refine-toggle')
    ).not.toBeInTheDocument();
    unmount();

    render(<Harness initial={{ on: 'turn' }} />);
    openRefine();
    expect(screen.getByTestId('target-refine-where')).toHaveTextContent(
      'Only turns where…No conditions'
    );
    // Inside agent is for spans only.
    expect(
      screen.queryByTestId('target-refine-within')
    ).not.toBeInTheDocument();
    expect(screen.getByTestId('target-refine-read')).toHaveTextContent(
      'Its own input and output'
    );
    expect(screen.getByTestId('target-refine-rule')).toHaveTextContent(
      'All must pass'
    );
  });

  it('counts the Refine rows not at their default, and keeps Refine closed', () => {
    render(
      <Harness
        initial={{
          on: 'tool_call',
          name: 'issue_refund',
          within: 'billing_agent',
          where: [{ field: 'app.customer_tier', op: '==', value: 'gold' }],
          aggregate: 'share',
          min_share: 0.9,
        }}
      />
    );
    const toggle = screen.getByTestId('target-refine-toggle');
    expect(toggle).toHaveTextContent('Refine · 3');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('target-refine')).not.toBeInTheDocument();
  });

  it('sends read and a share pass rule', () => {
    render(
      <Harness
        initial={{ on: 'tool_call', aggregate: 'share', min_share: 0.9 }}
      />
    );
    openRefine();
    openRow('target-refine-rule');
    openRow('target-refine-read');
    expect(
      screen.getByLabelText('Share that must pass, in percent')
    ).toHaveValue('90');
    fireEvent.change(screen.getByLabelText('As input'), {
      target: { value: 'ai.tool.arguments' },
    });
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'tool_call',
      read: { input: 'ai.tool.arguments' },
      aggregate: 'share',
      min_share: 0.9,
    });
    expect(screen.getByTestId('target-refine-read')).toHaveTextContent(
      'ai.tool.arguments and its own output'
    );
  });

  it("offers the API's readers, then the kind's keys, for read", () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    openRefine();
    openRow('target-refine-read');
    const input = screen.getByLabelText('As input');
    fireEvent.mouseDown(input);
    fireEvent.keyDown(input, { key: 'ArrowDown' });

    const options = within(screen.getByRole('listbox'))
      .getAllByRole('option')
      .map(o => o.textContent);
    expect(options).toEqual([
      'inputIts own input',
      "conversation.outputThe turn's output",
      'ai.tool.call.id',
      'ai.tool.name',
      'app.customer_tier',
    ]);
    expect(
      screen.getByText(/or event:<name> for an event/)
    ).toBeInTheDocument();
  });

  it('adds and removes condition rows by name, on one grid', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    openRefine();
    openRow('target-refine-where');
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));
    expect(screen.getAllByTestId('target-condition-row')).toHaveLength(2);
    // The headings are said once, above the rows.
    expect(screen.getAllByText('Operator')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: 'Remove condition 1' }));
    expect(screen.getAllByTestId('target-condition-row')).toHaveLength(1);
  });

  it('moves focus to the next row, the previous row, then Add condition, after a removal', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    openRefine();
    openRow('target-refine-where');
    const add = screen.getByRole('button', { name: 'Add condition' });
    fireEvent.click(add);
    fireEvent.click(add);
    fireEvent.click(add);
    const removeButtons = () =>
      screen.getAllByRole('button', { name: /^Remove condition/ });

    const next = removeButtons()[2];
    fireEvent.click(removeButtons()[1]);
    expect(next).toHaveFocus();

    const previous = removeButtons()[0];
    fireEvent.click(removeButtons()[1]);
    expect(previous).toHaveFocus();

    fireEvent.click(removeButtons()[0]);
    expect(screen.getByRole('button', { name: 'Add condition' })).toHaveFocus();
  });

  it('can save after custom spans left an empty row and the whole run was chosen', () => {
    render(<Harness initial={{ on: 'turn' }} />);
    fireEvent.click(screen.getByRole('button', { name: 'More targets' }));
    fireEvent.click(segment('Custom spans'));
    expect(screen.getAllByTestId('target-condition-row')).toHaveLength(1);
    fireEvent.click(segment('The whole run'));
    expect(mockPreviewArgs).toHaveBeenLastCalledWith('project-1', {
      on: 'run',
    });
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
    openRefine();
    openRow('target-refine-rule');
    const share = screen.getByLabelText('Share that must pass, in percent');
    expect(share).not.toHaveAttribute('aria-invalid', 'true');
    fireEvent.change(share, { target: { value: '0' } });
    expect(share).toHaveAttribute('aria-invalid', 'true');
    expect(
      within(screen.getByTestId('target-refine-rule')).getByText(
        /percentage above 0/
      )
    ).toBeInTheDocument();
  });

  it('warns inline about a key no recent span carries', () => {
    render(
      <Harness
        initial={{
          on: 'span',
          where: [{ field: 'app.tier', op: '==', value: 'gold' }],
        }}
      />
    );
    expect(screen.getByTestId('target-keys-warning')).toHaveTextContent(
      'No recent span carries app.tier.'
    );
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
    expect(screen.getByTestId('target-summary')).toHaveTextContent(
      'The summary appears once the metric is saved.'
    );
    openMatches();
    expect(screen.getByTestId('target-preview')).toHaveTextContent(
      'No project is selected, so there are no traces to preview.'
    );
  });
});

describe('MetricTargetBuilder matches', () => {
  it('reads nothing for the matches until they are opened', () => {
    render(
      <Harness
        initial={{ on: 'tool_call' }}
        estimateFor={{ metric_id: 'metric-1' }}
      />
    );
    expect(screen.queryByTestId('target-matches')).not.toBeInTheDocument();
    expect(mockPreviewOptions).toHaveBeenLastCalledWith({
      subject: null,
      endpointId: null,
      ready: true,
    });
    const toggle = screen.getByTestId('target-matches-toggle');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(toggle).toHaveTextContent('Hide recent traces');
    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ subject: { metric_id: 'metric-1' } })
    );
  });

  it('shows the counts and the samples, and announces them politely once', () => {
    const { rerender } = render(<Harness initial={{ on: 'tool_call' }} />);
    openMatches();
    const panel = screen.getByTestId('target-preview');
    expect(panel).toHaveTextContent('38tool calls in 27 traces');
    expect(panel).toHaveTextContent(
      "23 traces have no matching tool call; they'll be skipped."
    );
    expect(
      within(panel).getByRole('list', { name: 'Examples' })
    ).toHaveTextContent('issue_refund');
    expect(mockAnnounce).toHaveBeenCalledWith(
      "Preview: 38 tool calls in 27 traces. 23 traces have no matching tool call; they'll be skipped."
    );
    rerender(<Harness initial={{ on: 'tool_call' }} />);
    expect(mockAnnounce).toHaveBeenCalledTimes(1);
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
    openMatches();
    expect(screen.getByTestId('target-preview-no-traces')).toHaveTextContent(
      'No traces yet'
    );
  });

  it("shows the API's refusal of a bad target", () => {
    mockPreviewResult = {
      ...mockPreviewResult,
      data: undefined,
      error: new Error('API error: 422 - Invalid target: bad pattern'),
    };
    render(<Harness initial={{ on: 'tool_call' }} />);
    expect(screen.getByTestId('target-summary')).toHaveTextContent(
      'bad pattern'
    );
    openMatches();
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

  it('shows the estimate in the matches', () => {
    settled({ ...PREVIEW, estimate: ESTIMATE });
    render(
      <Harness
        initial={{ on: 'tool_call' }}
        estimateFor={{ metric_id: 'metric-1' }}
      />
    );
    openMatches();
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
    openMatches();
    const panel = screen.getByTestId('target-estimate');
    expect(panel).not.toHaveTextContent('$2.10');
    expect(panel).toHaveTextContent('Working out the estimate');
  });

  it('shows no estimate without a metric', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    openMatches();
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
    openMatches();
    expect(screen.getByTestId('target-availability')).toHaveTextContent(
      'Support APISeen in 30 of 42 recent traces'
    );
  });
});

describe('MetricTargetBuilder conditions', () => {
  function row() {
    return screen.getByRole('group', { name: 'Condition 1' });
  }
  function openWhere() {
    openRefine();
    openRow('target-refine-where');
  }

  it('lists special fields and catalogue keys by kind, without unique keys', () => {
    render(<Harness initial={{ on: 'tool_call' }} />);
    openWhere();
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));
    const field = within(row()).getByLabelText('Condition 1 field');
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
    openWhere();
    fireEvent.click(screen.getByRole('button', { name: 'Add condition' }));

    fireEvent.mouseDown(within(row()).getByLabelText('Condition 1 operator'));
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
    expect(
      within(row()).getByLabelText('Condition 1 number')
    ).toBeInTheDocument();

    fireEvent.mouseDown(within(row()).getByLabelText('Condition 1 operator'));
    fireEvent.click(screen.getByRole('option', { name: 'is set' }));
    expect(within(row()).getByText('No value')).toBeInTheDocument();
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
    openWhere();
    const value = within(row()).getByLabelText('Condition 1 value');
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
    openWhere();

    fireEvent.mouseDown(within(row()).getByLabelText('Condition 1 operator'));
    fireEvent.click(screen.getByRole('option', { name: 'is any of' }));
    expect(
      within(row()).getByLabelText('Condition 1 values')
    ).toBeInTheDocument();
    expect(within(row()).getByText('issue_refund')).toBeInTheDocument();

    fireEvent.mouseDown(within(row()).getByLabelText('Condition 1 operator'));
    fireEvent.click(screen.getByRole('option', { name: 'is' }));
    expect(within(row()).getByLabelText('Condition 1 value')).toHaveValue(
      'issue_refund'
    );
  });
});

describe('MetricTargetBuilder switching targets', () => {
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
    fireEvent.click(screen.getByRole('button', { name: 'More targets' }));
    fireEvent.click(segment('The whole run'));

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
    fireEvent.click(segment('Each turn'));
    expect(mockAnnounce).toHaveBeenCalledWith(
      expect.stringContaining('Name "issue_refund"')
    );

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    act(() => {
      jest.runOnlyPendingTimers();
    });
    expect(segment('Tool call')).toHaveFocus();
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
    fireEvent.click(segment('A step inside your agent'));
    expect(screen.getByTestId('target-switch-note')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Which one?'), {
      target: { value: 'issue_refund' },
    });
    expect(screen.queryByTestId('target-switch-note')).not.toBeInTheDocument();
  });

  it("marks the condition the API refused, with the API's words, and opens its row", () => {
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
    expect(
      within(row).getByLabelText('Condition 1 pattern')
    ).toHaveAccessibleDescription(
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
    openMatches();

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
    openMatches();
    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ endpointId: null, ready: true })
    );
  });

  it('holds the opened preview until the endpoints are read', () => {
    mockAvailabilityResult = {
      data: undefined,
      pending: true,
      isFetching: false,
      error: null,
    };
    render(<Harness initial={{ on: 'tool_call' }} />);
    openMatches();
    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ ready: false })
    );
  });

  it('keeps reading the last endpoint while a changed target is checked', () => {
    endpoints(41, 3);
    const { rerender } = render(<Harness initial={{ on: 'tool_call' }} />);
    openMatches();
    mockAvailabilityResult = { ...mockAvailabilityResult, pending: true };
    rerender(<Harness initial={{ on: 'tool_call' }} />);

    expect(mockPreviewOptions).toHaveBeenLastCalledWith(
      expect.objectContaining({ endpointId: 'travel', ready: true })
    );
  });

  it("offers the endpoint's agents for Inside agent once the list opens", () => {
    endpoints(41, 3);
    render(<Harness initial={{ on: 'tool_call' }} />);
    openMatches();
    openRefine();
    openRow('target-refine-within');
    expect(mockEndpointReport).toHaveBeenLastCalledWith('travel', 7, false);

    const field = screen.getByLabelText('Agent');
    fireEvent.mouseDown(field);
    fireEvent.keyDown(field, { key: 'ArrowDown' });

    expect(mockEndpointReport).toHaveBeenLastCalledWith('travel', 7, true);
    expect(
      screen.getByRole('option', { name: 'trip_coordinator' })
    ).toBeInTheDocument();
  });
});

describe('MetricTargetBuilder accessibility', () => {
  it('has no axe violations with a step, Refine and its rows, and the matches open', async () => {
    const { container } = render(
      <Harness
        initial={{
          on: 'tool_call',
          name: 'issue_refund',
          within: 'billing_agent',
          where: [{ field: 'app.customer_tier', op: '==', value: 'gold' }],
          aggregate: 'share',
          min_share: 0.9,
        }}
        estimateFor={{ metric_id: 'metric-1' }}
      />
    );
    expect(await axe(container)).toHaveNoViolations();
    openRefine();
    openRow('target-refine-where');
    openRow('target-refine-within');
    openRow('target-refine-read');
    openRow('target-refine-rule');
    openMatches();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('has no axe violations for custom spans with a key warning', async () => {
    const { container } = render(
      <Harness
        initial={{
          on: 'span',
          where: [{ field: 'app.tier', op: '==', value: 'gold' }],
        }}
      />
    );
    expect(await axe(container)).toHaveNoViolations();
  });
});
