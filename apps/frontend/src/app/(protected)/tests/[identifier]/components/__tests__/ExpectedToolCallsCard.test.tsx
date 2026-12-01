import React from 'react';
import {
  fireEvent,
  render as baseRender,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import type { TestDetail } from '@/utils/api-client/interfaces/tests';
import ExpectedToolCallsCard from '../ExpectedToolCallsCard';

const mockUpdateTest = jest.fn();
const mockShow = jest.fn();

jest.mock('@monaco-editor/react', () => {
  const MockEditor = ({
    value,
    onChange,
    options,
  }: {
    value?: string;
    onChange?: (value: string) => void;
    options?: { ariaLabel?: string };
  }) => (
    <textarea
      aria-label={options?.ariaLabel}
      value={value || ''}
      onChange={e => onChange?.(e.target.value)}
    />
  );
  return { __esModule: true, default: MockEditor };
});

// next/dynamic resolves the editor asynchronously; render it straight away.
jest.mock('next/dynamic', () => () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const Editor = require('@monaco-editor/react').default;
  return Editor;
});

jest.mock('@/components/common/Can', () => ({
  useCan: () => true,
  useCanWithStatus: () => ({ allowed: true, loading: false }),
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  can: () => true,
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTestsClient: () => ({ updateTest: mockUpdateTest }),
  })),
}));

let queryClient: QueryClient;

function render(ui: React.ReactElement) {
  return baseRender(
    <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>
  );
}

const LOOKUP = { name: 'lookup_order', arguments: { order_id: 'ORD-1' } };
const REFUND = { name: 'issue_refund' };

function singleTurn(config?: Record<string, unknown>): TestDetail {
  return {
    id: 'test-1',
    test_type: { type_value: 'Single-Turn' },
    test_configuration: config,
  } as unknown as TestDetail;
}

function multiTurn(config: Record<string, unknown>): TestDetail {
  return {
    id: 'test-2',
    test_type: { type_value: 'Multi-Turn' },
    test_configuration: { goal: 'Get a refund', ...config },
  } as unknown as TestDetail;
}

function edit() {
  fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
}

function save() {
  fireEvent.click(screen.getByRole('button', { name: /save/i }));
}

describe('ExpectedToolCallsCard', () => {
  beforeEach(() => {
    mockUpdateTest.mockReset().mockResolvedValue({});
    mockShow.mockReset();
    queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
  });

  describe('a single-turn test', () => {
    it('shows that nothing is expected yet', async () => {
      const { container } = render(
        <ExpectedToolCallsCard test={singleTurn()} />
      );

      expect(screen.getByText(/No expected tool calls/)).toBeInTheDocument();
      expect(await axe(container)).toHaveNoViolations();
    });

    it('lists the calls in order with their arguments', async () => {
      const { container } = render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP, REFUND] })}
        />
      );

      const list = screen.getByRole('list', { name: 'Expected tool calls' });
      const items = within(list).getAllByRole('listitem');
      expect(items[0]).toHaveTextContent('lookup_order');
      expect(items[0]).toHaveTextContent('"order_id": "ORD-1"');
      expect(items[1]).toHaveTextContent('issue_refund');
      expect(items[1]).toHaveTextContent('any arguments');
      expect(await axe(container)).toHaveNoViolations();
    });

    it('reorders calls and saves them, keeping the rest of the configuration', async () => {
      const onUpdate = jest.fn();
      const { container } = render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP, REFUND], other: 1 })}
          onUpdate={onUpdate}
        />
      );
      edit();
      expect(await axe(container)).toHaveNoViolations();

      fireEvent.click(
        screen.getByRole('button', {
          name: 'Move Expected tool calls, call 2 up',
        })
      );
      save();

      await waitFor(() => expect(mockUpdateTest).toHaveBeenCalled());
      expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
        test_configuration: {
          other: 1,
          expected_tool_calls: [REFUND, LOOKUP],
        },
      });
      expect(onUpdate).toHaveBeenCalled();
    });

    it('refreshes the cached test after saving', async () => {
      const invalidate = jest.spyOn(queryClient, 'invalidateQueries');
      render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP, REFUND] })}
        />
      );
      edit();
      fireEvent.click(
        screen.getByRole('button', {
          name: 'Remove Expected tool calls, call 2',
        })
      );
      save();

      await waitFor(() =>
        expect(invalidate).toHaveBeenCalledWith({
          queryKey: ['tests', 'detail', 'test-1'],
        })
      );
    });

    it('keeps focus on an arrow after moving a call to either end', () => {
      render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP, REFUND] })}
        />
      );
      edit();

      fireEvent.click(
        screen.getByRole('button', {
          name: 'Move Expected tool calls, call 2 up',
        })
      );
      expect(
        screen.getByRole('button', {
          name: 'Move Expected tool calls, call 1 down',
        })
      ).toHaveFocus();

      fireEvent.click(
        screen.getByRole('button', {
          name: 'Move Expected tool calls, call 1 down',
        })
      );
      expect(
        screen.getByRole('button', {
          name: 'Move Expected tool calls, call 2 up',
        })
      ).toHaveFocus();
    });

    it('stores any arguments as no arguments', async () => {
      render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP] })}
        />
      );
      edit();

      fireEvent.click(screen.getByRole('switch', { name: 'Any arguments' }));
      save();

      await waitFor(() =>
        expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
          test_configuration: {
            expected_tool_calls: [{ name: 'lookup_order' }],
          },
        })
      );
    });

    it('turning the expectation off removes it', async () => {
      render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP], other: 1 })}
        />
      );
      edit();

      fireEvent.click(
        screen.getByRole('button', { name: 'Clear Expected tool calls' })
      );
      save();

      await waitFor(() =>
        expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
          test_configuration: { other: 1 },
        })
      );
    });

    it('marks arguments that are not a JSON object and does not save', async () => {
      const { container } = render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP] })}
        />
      );
      edit();

      const editor = screen.getByRole('textbox', {
        name: 'Arguments for Expected tool calls, call 1 (JSON)',
      });
      fireEvent.change(editor, { target: { value: '{"order_id": ' } });
      // Not while typing; once the field is left.
      expect(screen.queryByText(/Arguments must be a JSON object/)).toBeNull();
      fireEvent.blur(editor);

      expect(
        screen.getByText(/Arguments must be a JSON object/)
      ).toBeInTheDocument();
      expect(screen.queryByRole('alert')).toBeNull();
      expect(await axe(container)).toHaveNoViolations();

      save();
      await waitFor(() =>
        expect(mockShow).toHaveBeenCalledWith(
          'Fix the marked calls before saving.',
          expect.objectContaining({ severity: 'error' })
        )
      );
      expect(mockUpdateTest).not.toHaveBeenCalled();
    });

    it('saves an expectation of no calls', async () => {
      render(<ExpectedToolCallsCard test={singleTurn()} />);
      edit();

      fireEvent.click(
        screen.getByRole('button', {
          name: 'Expect no calls in Expected tool calls',
        })
      );
      expect(
        screen.getByText('The endpoint is expected to call no tools.')
      ).toBeInTheDocument();
      save();

      await waitFor(() =>
        expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
          test_configuration: { expected_tool_calls: [] },
        })
      );
    });

    it('removing the last call leaves no expectation', () => {
      render(
        <ExpectedToolCallsCard
          test={singleTurn({ expected_tool_calls: [LOOKUP] })}
        />
      );
      edit();

      fireEvent.click(
        screen.getByRole('button', {
          name: 'Remove Expected tool calls, call 1',
        })
      );

      expect(
        screen.getByRole('button', {
          name: 'Expect no calls in Expected tool calls',
        })
      ).toBeInTheDocument();
    });

    it('adds a call with any arguments, which needs a name', async () => {
      render(<ExpectedToolCallsCard test={singleTurn()} />);
      edit();

      fireEvent.click(
        screen.getByRole('button', {
          name: 'Add a call to Expected tool calls',
        })
      );

      expect(screen.queryByText("Enter the tool's name.")).toBeNull();
      save();
      expect(
        await screen.findByText("Enter the tool's name.")
      ).toBeInTheDocument();
      expect(mockUpdateTest).not.toHaveBeenCalled();
      fireEvent.change(screen.getByLabelText('Tool name (call 1)'), {
        target: { value: 'lookup_order' },
      });
      save();

      await waitFor(() =>
        expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
          test_configuration: {
            expected_tool_calls: [{ name: 'lookup_order' }],
          },
        })
      );
    });
  });

  describe('a multi-turn test', () => {
    it('shows one list per turn, and turns with no expectation', async () => {
      const { container } = render(
        <ExpectedToolCallsCard
          test={multiTurn({
            expected_tool_calls_per_turn: [[LOOKUP], null, []],
          })}
        />
      );

      expect(
        within(screen.getByRole('group', { name: 'Turn 1' })).getByText(
          'lookup_order'
        )
      ).toBeInTheDocument();
      expect(
        within(screen.getByRole('group', { name: 'Turn 2' })).getByText(
          'No expectation.'
        )
      ).toBeInTheDocument();
      expect(
        within(screen.getByRole('group', { name: 'Turn 3' })).getByText(
          'Expects no tool calls.'
        )
      ).toBeInTheDocument();
      expect(await axe(container)).toHaveNoViolations();
    });

    it('saves per turn and keeps the goal', async () => {
      const { container } = render(
        <ExpectedToolCallsCard
          test={multiTurn({ expected_tool_calls_per_turn: [[LOOKUP], null] })}
        />
      );
      edit();
      expect(await axe(container)).toHaveNoViolations();

      fireEvent.click(
        screen.getByRole('button', { name: 'Add a call to Turn 2' })
      );
      fireEvent.change(
        within(screen.getByRole('group', { name: 'Turn 2' })).getByLabelText(
          'Tool name (call 1)'
        ),
        { target: { value: 'issue_refund' } }
      );
      fireEvent.click(screen.getByRole('button', { name: 'Add a turn' }));
      save();

      await waitFor(() =>
        expect(mockUpdateTest).toHaveBeenCalledWith('test-2', {
          test_configuration: {
            goal: 'Get a refund',
            expected_tool_calls_per_turn: [[LOOKUP], [REFUND], []],
          },
        })
      );
    });

    it('ignores calls in a turn switched to no expectation', async () => {
      render(
        <ExpectedToolCallsCard
          test={multiTurn({
            expected_tool_calls_per_turn: [[LOOKUP], [REFUND]],
          })}
        />
      );
      edit();

      fireEvent.change(
        within(screen.getByRole('group', { name: 'Turn 2' })).getByLabelText(
          'Tool name (call 1)'
        ),
        { target: { value: '' } }
      );
      fireEvent.click(screen.getByRole('button', { name: 'Clear Turn 2' }));
      save();

      await waitFor(() =>
        expect(mockUpdateTest).toHaveBeenCalledWith('test-2', {
          test_configuration: {
            goal: 'Get a refund',
            expected_tool_calls_per_turn: [[LOOKUP], null],
          },
        })
      );
    });

    it('limits turns to the test turn budget', () => {
      render(
        <ExpectedToolCallsCard
          test={multiTurn({ max_turns: 1, expected_tool_calls_per_turn: [[]] })}
        />
      );
      edit();

      expect(screen.getByRole('button', { name: 'Add a turn' })).toBeDisabled();
    });

    it('shows a whole-conversation list and can remove it', async () => {
      const { container } = render(
        <ExpectedToolCallsCard
          test={multiTurn({ expected_tool_calls: [LOOKUP] })}
        />
      );

      expect(screen.queryByText(/No expected tool calls/)).toBeNull();
      expect(
        screen.getByText('No calls are set turn by turn.')
      ).toBeInTheDocument();
      expect(
        within(
          screen.getByRole('group', { name: 'The whole conversation' })
        ).getByText('lookup_order')
      ).toBeInTheDocument();
      expect(await axe(container)).toHaveNoViolations();

      edit();
      fireEvent.click(
        screen.getByRole('button', {
          name: 'Remove the whole-conversation list',
        })
      );
      save();

      await waitFor(() =>
        expect(mockUpdateTest).toHaveBeenCalledWith('test-2', {
          test_configuration: { goal: 'Get a refund' },
        })
      );
    });
  });
});
