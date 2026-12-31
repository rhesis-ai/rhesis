/* eslint-disable @typescript-eslint/no-explicit-any */
import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@/test-utils';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import shapes from '../../../../../../../tests/fixtures/test_shapes.json';
import TestConfigurationCard from '../TestConfigurationCard';
import type { TestSpec } from '@/utils/api-client/interfaces/test-spec';
import type {
  TestDetail,
  TestEvaluationEntry,
} from '@/utils/api-client/interfaces/tests';

const SHAPES = shapes as unknown as Record<string, TestSpec>;

// Axe over a whole card is slow on a loaded CI runner.
jest.setTimeout(30000);
const mockSave = jest.fn();
const mockShow = jest.fn();
const mockEvaluation = jest.fn();

jest.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: jest.fn(), push: jest.fn() }),
  usePathname: () => '/tests/test-1',
}));
jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
  isAuthenticated: () => true,
}));
jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));
jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));
jest.mock('@/hooks/useFiles', () => ({
  useFiles: () => ({
    files: [
      {
        id: '00000000-0000-4000-8000-0000000000f1',
        filename: 'receipt.pdf',
        content_type: 'application/pdf',
        size_bytes: 1200,
      },
    ],
    isLoading: false,
    totalSizeBytes: 1200,
    uploadFiles: jest.fn(),
    deleteFile: jest.fn(),
  }),
}));
jest.mock('@/components/common/MultiFileUpload', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/components/common/FileAttachmentList', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock(
  '@/app/(protected)/endpoints/[identifier]/components/JsonMonacoField',
  () => ({
    __esModule: true,
    default: ({ value, onChange, ariaLabel }: any) => (
      <textarea
        aria-label={ariaLabel}
        value={value}
        onChange={e => onChange(e.target.value)}
      />
    ),
  })
);
jest.mock('@/utils/api-client/test-spec-api', () => {
  const actual = jest.requireActual('@/utils/api-client/test-spec-api');
  return { ...actual, saveTestSpec: (...args: any[]) => mockSave(...args) };
});
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({
      getTestEvaluation: (...args: any[]) => mockEvaluation(...args),
      getTestInterpretation: jest.fn().mockResolvedValue({
        interpreted: false,
        usable: true,
      }),
    }),
  })),
}));
jest.mock('@/app/(protected)/metrics/components/MetricTargetBuilder', () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock('@/hooks/useLookups', () => ({
  useMetricTargetOptions: () => ({ data: { targets: [], operators: [] } }),
}));

const ENTRIES: TestEvaluationEntry[] = [
  {
    metric: {
      id: 'm-correct',
      name: 'Answer Correctness',
    },
    needs: ['response'],
    sources: [
      { kind: 'test_set', id: 's1', name: 'Core' },
      { kind: 'test_set', id: 's2', name: 'Regression' },
    ],
  },
  {
    metric: { id: 'm-tone', name: 'Tone', description: 'Friendly replies.' },
    sources: [{ kind: 'test', id: 'test-1' }],
  },
  {
    metric: { id: 'm-goal', name: 'Goal Achievement' },
    needs: ['goal'],
    sources: [{ kind: 'project', id: null, name: null }],
  },
];

function testOf(spec: TestSpec, extra: Partial<TestDetail> = {}): TestDetail {
  return { id: 'test-1', ...spec, ...extra } as unknown as TestDetail;
}

function renderCard(spec: TestSpec, extra: Partial<TestDetail> = {}) {
  return render(<TestConfigurationCard test={testOf(spec, extra)} editable />);
}

function openTab(name: string) {
  fireEvent.click(screen.getByRole('tab', { name }));
}

function startEditing() {
  fireEvent.click(screen.getByRole('button', { name: /edit/i }));
}

beforeEach(() => {
  mockSave.mockReset().mockResolvedValue(undefined);
  mockShow.mockReset();
  mockEvaluation.mockReset().mockResolvedValue(ENTRIES);
});

describe('TestConfigurationCard', () => {
  it.each(['one_message', 'given_history', 'history_then_simulation'])(
    'shows and edits the %s shape on every tab with no axe violations',
    async name => {
      const { container } = renderCard(SHAPES[name]);
      for (const tab of [
        'Conversation',
        'Simulation',
        'Evaluation',
        'Parameters',
      ]) {
        openTab(tab);
        expect(await axe(container)).toHaveNoViolations();
      }
      startEditing();
      for (const tab of [
        'Conversation',
        'Simulation',
        'Evaluation',
        'Parameters',
      ]) {
        openTab(tab);
        expect(await axe(container)).toHaveNoViolations();
      }
    }
  );

  it('shows history with the reply it holds, without a facet label', () => {
    renderCard(SHAPES.given_history);
    expect(screen.getAllByText('Earlier conversation, not sent')).toHaveLength(
      2
    );
    expect(screen.getAllByText('Reply')).toHaveLength(2);
    expect(screen.queryByText(/scripted|simulated/i)).toBeNull();
  });

  it('sets up a simulation from view mode and needs a goal to save', async () => {
    renderCard(SHAPES.one_message);
    openTab('Simulation');
    expect(screen.getByText('No simulation')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Set up simulation' }));
    expect(
      screen.getByRole('button', { name: 'Remove simulation' })
    ).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(mockSave).not.toHaveBeenCalled();
    expect(
      await screen.findByText('Goal: a simulation needs a goal')
    ).toBeInTheDocument();

    fireEvent.change(screen.getByRole('textbox', { name: /goal/i }), {
      target: { value: 'Book a table' },
    });
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    const [, spec] = mockSave.mock.calls[0];
    expect(spec.simulation).toMatchObject({
      goal: 'Book a table',
      max_messages: 10,
    });
    expect(spec.messages).toEqual(SHAPES.one_message.messages);
  });

  it('lists each metric with where it comes from, and its reference values', async () => {
    renderCard(SHAPES.one_message, { attached_metric_ids: ['m-tone'] as any });
    openTab('Evaluation');
    expect(await screen.findByText('from the test set Core')).toBeVisible();
    expect(screen.getByText('from the test set Regression')).toBeVisible();
    expect(screen.getByText('added on this test')).toBeVisible();
    expect(
      screen.getByText(
        'Answer Correctness compares each reply with its expected response.'
      )
    ).toBeVisible();
    expect(screen.queryByText(/no expected response/)).toBeNull();
  });

  it('lists a project default only when the test has what it reads', async () => {
    const { unmount } = renderCard(SHAPES.one_message);
    openTab('Evaluation');
    await screen.findByText('from the test set Core');
    expect(screen.queryByText('Goal Achievement')).toBeNull();
    unmount();

    renderCard(SHAPES.simulation_only);
    openTab('Evaluation');
    expect(
      await screen.findByText('from the project’s defaults')
    ).toBeVisible();
    expect(
      screen.getByText(
        'Goal Achievement reads the goal and restrictions in Simulation.'
      )
    ).toBeVisible();
  });

  it('writes the expected response in the turn', async () => {
    renderCard(SHAPES.one_message);
    expect(screen.getByText('Paris')).toBeVisible();
    startEditing();
    expect(screen.queryByRole('button', { name: 'You write it' })).toBeNull();
    fireEvent.change(
      screen.getByRole('textbox', { name: 'Expected response' }),
      { target: { value: 'Paris, France' } }
    );
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    expect(mockSave.mock.calls[0][1].expect.replies).toEqual([
      { response: 'Paris, France' },
    ]);
    // The page still holds the old test until it refreshes.
    expect(await screen.findByText('Paris, France')).toBeVisible();
    expect(screen.getByRole('button', { name: /edit/i })).toBeVisible();
  });

  it('says which turn has no expected response, and opens it to write', async () => {
    renderCard({ ...SHAPES.one_message, expect: {} });
    openTab('Evaluation');
    expect(
      await screen.findByText(/This test has no expected response/)
    ).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: 'Write an expected response' })
    );
    expect(
      screen.getByRole('textbox', { name: 'Expected response' })
    ).toHaveFocus();
  });

  it('lets the test write a reply, and hands the choice back', async () => {
    renderCard(SHAPES.one_message);
    startEditing();
    fireEvent.click(screen.getByRole('button', { name: 'Add turn' }));
    const choice = within(screen.getByRole('group', { name: 'Reply Turn 1' }));
    const endpoint = choice.getByRole('button', {
      name: 'Your endpoint answers',
    });
    const written = choice.getByRole('button', { name: 'You write it' });
    expect(endpoint).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(written);
    expect(written).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('textbox', { name: 'Reply' })).toHaveValue('Paris');
    expect(
      screen.getByText(/^Your endpoint gets this turn together/)
    ).toBeVisible();

    // Clicking the chosen one again changes nothing.
    fireEvent.click(written);
    expect(screen.getByRole('textbox', { name: 'Reply' })).toHaveValue('Paris');

    fireEvent.click(endpoint);
    expect(screen.queryByRole('textbox', { name: 'Reply' })).toBeNull();
    expect(
      screen.getAllByRole('textbox', { name: 'Expected response' })[0]
    ).toHaveValue('Paris');
  });

  it('says plainly why a test whose last turn is history is refused', async () => {
    renderCard(SHAPES.one_message);
    startEditing();
    fireEvent.click(screen.getByRole('button', { name: 'Add turn' }));
    fireEvent.click(screen.getByRole('button', { name: 'You write it' }));
    fireEvent.click(
      screen.getByRole('button', { name: 'Remove turn: Turn 2' })
    );
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(mockSave).not.toHaveBeenCalled();
    expect(
      await screen.findByText(/^You write the reply of the last turn/)
    ).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: 'Your endpoint answers' })
    );
    expect(
      screen.getByRole('textbox', { name: 'Expected response' })
    ).toHaveValue('Paris');
    expect(
      screen.getByRole('textbox', { name: 'Expected response' })
    ).toHaveFocus();
  });

  it('adds expected context to a reply', async () => {
    renderCard(SHAPES.one_message);
    openTab('Evaluation');
    await screen.findByText('from the test set Core');
    startEditing();
    fireEvent.click(screen.getByRole('button', { name: 'Add context' }));
    fireEvent.change(
      screen.getByRole('textbox', {
        name: 'Expected context 1 in turn 1',
      }),
      { target: { value: 'France facts' } }
    );
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    expect(mockSave.mock.calls[0][1].expect.replies[0]).toMatchObject({
      context: ['France facts'],
    });
  });

  it('moves the keyboard to added context, and on after removing it', async () => {
    renderCard(SHAPES.one_message);
    openTab('Evaluation');
    await screen.findByText('from the test set Core');
    startEditing();
    const add = () => screen.getByRole('button', { name: 'Add context' });
    fireEvent.click(add());
    expect(
      screen.getByRole('textbox', { name: 'Expected context 1 in turn 1' })
    ).toHaveFocus();
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Remove expected context 1 in turn 1',
      })
    );
    expect(add()).toHaveFocus();
  });

  it.each([
    ['{{ expected.response }}', /This test has no expected response/],
    ['{{ expected }}', /nothing to compare with yet/],
  ])(
    'asks for the response a metric just written needs (%s)',
    async (name, asked) => {
      renderCard({
        ...SHAPES.one_message,
        expect: {},
        metrics: [
          {
            id: 'aaaaaaaa-0000-4000-8000-000000000001',
            name: 'Same answer',
            class_name: 'CategoricalJudge',
            backend: 'rhesis',
            evaluation_prompt: `Same as ${name}?`,
          },
        ],
      } as any);
      mockEvaluation.mockResolvedValue([]);
      openTab('Evaluation');
      expect((await screen.findAllByText(asked)).length).toBeGreaterThan(0);
    }
  );

  it('detaches an attached metric on save', async () => {
    renderCard(SHAPES.one_message, { attached_metric_ids: ['m-tone'] as any });
    openTab('Evaluation');
    await screen.findByText('added on this test');
    startEditing();
    fireEvent.click(screen.getByRole('button', { name: 'Remove Tone' }));
    expect(
      screen.queryByRole('button', { name: 'Remove Answer Correctness' })
    ).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    expect(mockSave.mock.calls[0][2]).toMatchObject({
      attached_metric_ids: [],
    });
  });

  it('shows a test metric pinned to one reply read-only', async () => {
    renderCard(SHAPES.metric_on_reply);
    openTab('Evaluation');
    expect(await screen.findAllByText('on turn 2')).not.toHaveLength(0);
    expect(screen.getAllByText('written for this test')).not.toHaveLength(0);
  });

  it('warns a metric pinned to one turn about that turn only', async () => {
    const metric = {
      ...SHAPES.metric_on_reply.metrics[0],
      evaluation_prompt: 'Same as {{ expected.response }}?',
    };
    const spec = { ...SHAPES.metric_on_reply, metrics: [metric] };
    mockEvaluation.mockResolvedValue([]);
    const { unmount } = renderCard(spec);
    openTab('Evaluation');
    expect(
      await screen.findByText(/^Turn 2 has no expected response to compare/)
    ).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: 'Write an expected response' })
    );
    const fields = screen.getAllByRole('textbox', {
      name: 'Expected response',
    });
    expect(fields[1]).toHaveFocus();
    unmount();

    renderCard({ ...spec, expect: { replies: [{}, { response: 'Basic' }] } });
    openTab('Evaluation');
    await screen.findByText('on turn 2');
    expect(screen.queryByText(/no expected response/)).toBeNull();
  });

  it.each([
    [0, 1],
    [5, 0],
  ])(
    'says a metric has nothing to judge only on history (turn index %i)',
    async (value, shown) => {
      const metric = SHAPES.metric_on_reply.metrics[0];
      const pinned = {
        ...metric,
        target: {
          ...metric.target,
          where: [{ field: 'rhesis.turn.index', op: '==', value }],
        },
      };
      mockEvaluation.mockResolvedValue([]);
      renderCard({ ...SHAPES.metric_on_reply, metrics: [pinned] } as any);
      startEditing();
      fireEvent.click(screen.getByRole('button', { name: 'You write it' }));
      openTab('Evaluation');
      await screen.findByText(`on turn ${value + 1}`);
      expect(
        screen.queryAllByText(
          /is written in the test, so this metric has nothing to judge/
        )
      ).toHaveLength(shown);
    }
  );

  it.each([
    ['tool_calls', 'expected tool calls'],
    ['context', 'expected context'],
    ['restrictions', 'restrictions'],
  ])(
    'says when the test lacks what a metric needs (%s)',
    async (need, what) => {
      mockEvaluation.mockResolvedValue([{ ...ENTRIES[0], needs: [need] }]);
      renderCard({ ...SHAPES.one_message, expect: {} });
      openTab('Evaluation');
      expect(
        await screen.findByText(
          `This test has no ${what}, so this metric can’t judge it.`
        )
      ).toBeVisible();
    }
  );

  it('refuses parameters that are not a JSON object', async () => {
    renderCard(SHAPES.one_message);
    openTab('Parameters');
    startEditing();
    fireEvent.change(screen.getByRole('textbox', { name: 'Parameters' }), {
      target: { value: '[1, 2]' },
    });
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    expect(mockSave).not.toHaveBeenCalled();
    expect(
      await screen.findByText('Parameters must be a JSON object.')
    ).toBeInTheDocument();
  });
});
