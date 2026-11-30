import React from 'react';
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import '@testing-library/jest-dom';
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
        screen.getByRole('switch', { name: 'Expect tool calls' })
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

      expect(screen.getByRole('alert')).toHaveTextContent(
        'Arguments must be a JSON object'
      );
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

    it('adds a call with any arguments, which needs a name', async () => {
      render(<ExpectedToolCallsCard test={singleTurn()} />);
      edit();

      fireEvent.click(
        screen.getByRole('switch', { name: 'Expect tool calls' })
      );
      fireEvent.click(
        screen.getByRole('button', {
          name: 'Add a call to Expected tool calls',
        })
      );

      expect(screen.getByText("Enter the tool's name.")).toBeInTheDocument();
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
        screen.getByRole('switch', { name: 'Expect calls in turn 2' })
      );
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

    it('says when the test also lists calls for the whole conversation', () => {
      render(
        <ExpectedToolCallsCard
          test={multiTurn({
            expected_tool_calls: [LOOKUP],
            expected_tool_calls_per_turn: [[LOOKUP]],
          })}
        />
      );

      expect(
        screen.getByText(/also lists 1 calls for the whole conversation/)
      ).toBeInTheDocument();
    });
  });
});
