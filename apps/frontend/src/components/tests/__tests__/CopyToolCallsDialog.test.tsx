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
import CopyToolCallsButton from '../CopyToolCallsButton';

const mockGetTraceToolCalls = jest.fn();
const mockGetTest = jest.fn();
const mockUpdateTest = jest.fn();
const mockShow = jest.fn();

jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));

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
    getTelemetryClient: () => ({ getTraceToolCalls: mockGetTraceToolCalls }),
    getTestsClient: () => ({
      getTest: mockGetTest,
      updateTest: mockUpdateTest,
    }),
  })),
}));

const LOOKUP = { name: 'lookup_order', arguments: { order_id: 'ORD-1' } };
const REFUND = { name: 'issue_refund', arguments: { amount: 40 } };

function render(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return baseRender(
    <QueryClientProvider client={client}>{ui}</QueryClientProvider>
  );
}

async function open() {
  render(<CopyToolCallsButton traceId="t-1" projectId="p-1" testId="test-1" />);
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Use these as expected tool calls',
    })
  );
  return screen.getByRole('dialog');
}

describe('CopyToolCallsDialog', () => {
  beforeEach(() => {
    mockGetTraceToolCalls.mockReset();
    mockGetTest.mockReset();
    mockUpdateTest.mockReset().mockResolvedValue({});
    mockShow.mockReset();
  });

  it('shows the trace calls next to the test calls and saves them', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [LOOKUP, REFUND],
      per_turn: [[LOOKUP, REFUND]],
      turns: 1,
    });
    mockGetTest.mockResolvedValue({
      id: 'test-1',
      turns: [
        {
          input: 'Where is my order?',
          expect: { tool_calls: [{ name: 'old' }] },
        },
      ],
      expect: {},
      metrics: [],
    });

    const dialog = await open();
    const fromTrace = await within(dialog).findByRole('group', {
      name: 'From this trace',
    });
    expect(within(fromTrace).getByText('lookup_order')).toBeInTheDocument();
    expect(
      within(
        within(dialog).getByRole('group', { name: "The test's current calls" })
      ).getByText('old')
    ).toBeInTheDocument();
    expect(mockGetTraceToolCalls).toHaveBeenCalledWith('t-1', 'p-1');
    expect(await axe(document.body)).toHaveNoViolations();

    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Save as expected calls' })
    );

    await waitFor(() =>
      expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
        turns: [
          {
            input: 'Where is my order?',
            files: [],
            expect: { tool_calls: [LOOKUP, REFUND] },
          },
        ],
        simulation: null,
        expect: {},
        metrics: [],
      })
    );
    expect(mockShow).toHaveBeenCalledWith(
      'Expected tool calls saved on the test',
      expect.objectContaining({ severity: 'success' })
    );
  });

  it('reads the test again each time it opens, so a later edit is not undone', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [LOOKUP],
      per_turn: [[LOOKUP]],
      turns: 1,
    });
    mockGetTest
      .mockResolvedValueOnce({
        id: 'test-1',
        turns: [{ input: 'First', expect: { tool_calls: null } }],
        expect: {},
        metrics: [],
      })
      .mockResolvedValue({
        id: 'test-1',
        turns: [{ input: 'Edited', expect: { tool_calls: null } }],
        expect: {},
        metrics: [],
      });

    const dialog = await open();
    await within(dialog).findByRole('group', { name: 'From this trace' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());

    fireEvent.click(
      screen.getByRole('button', { name: 'Use these as expected tool calls' })
    );
    const reopened = screen.getByRole('dialog');
    await waitFor(() => expect(mockGetTest).toHaveBeenCalledTimes(2));
    const confirm = within(reopened).getByRole('button', {
      name: 'Save as expected calls',
    });
    await waitFor(() => expect(confirm).toBeEnabled());
    fireEvent.click(confirm);

    await waitFor(() =>
      expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
        turns: [
          { input: 'Edited', files: [], expect: { tool_calls: [LOOKUP] } },
        ],
        simulation: null,
        expect: {},
        metrics: [],
      })
    );
  });

  it('can drop the arguments', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [LOOKUP],
      per_turn: [[LOOKUP]],
      turns: 1,
    });
    mockGetTest.mockResolvedValue({
      id: 'test-1',
      turns: [{ input: 'Where is my order?', expect: { tool_calls: null } }],
      expect: {},
      metrics: [],
    });

    const dialog = await open();
    fireEvent.click(
      await within(dialog).findByRole('switch', { name: 'Keep the arguments' })
    );
    expect(within(dialog).getByText('any arguments')).toBeInTheDocument();
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Save as expected calls' })
    );

    await waitFor(() =>
      expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
        turns: [
          {
            input: 'Where is my order?',
            files: [],
            expect: { tool_calls: [{ name: 'lookup_order' }] },
          },
        ],
        simulation: null,
        expect: {},
        metrics: [],
      })
    );
  });

  it('replaces the calls turn by turn on a scripted conversation', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [LOOKUP, REFUND],
      per_turn: [[LOOKUP], [], [REFUND]],
      turns: 3,
    });
    mockGetTest.mockResolvedValue({
      id: 'test-1',
      turns: [
        { input: 'Hi', reply: 'Hello' },
        { input: 'My order?' },
        { input: 'Refund it' },
      ],
      expect: { goal: 'Get a refund', tool_calls: [{ name: 'old' }] },
      metrics: [],
    });

    const dialog = await open();
    expect(
      await within(dialog).findByRole('list', {
        name: 'From this trace, turn 3',
      })
    ).toHaveTextContent('issue_refund');
    expect(
      within(dialog).getByRole('list', {
        name: "The test's current calls, the whole conversation",
      })
    ).toHaveTextContent('old');
    expect(
      within(dialog).getByText(/Saving also removes the test's list/)
    ).toBeInTheDocument();
    expect(await axe(document.body)).toHaveNoViolations();
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Save as expected calls' })
    );

    await waitFor(() =>
      expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
        turns: [
          { input: 'Hi', files: [], reply: 'Hello', expect: {} },
          { input: 'My order?', files: [], expect: { tool_calls: [] } },
          { input: 'Refund it', files: [], expect: { tool_calls: [REFUND] } },
        ],
        simulation: null,
        expect: { goal: 'Get a refund' },
        metrics: [],
      })
    );
  });

  it('puts the whole run on the conversation of a simulated test', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [LOOKUP, REFUND],
      per_turn: [[LOOKUP], [REFUND]],
      turns: 2,
    });
    mockGetTest.mockResolvedValue({
      id: 'test-1',
      turns: [],
      simulation: { max_turns: 4 },
      expect: { goal: 'Get a refund' },
      metrics: [],
    });

    const dialog = await open();
    await within(dialog).findByRole('group', { name: 'From this trace' });
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Save as expected calls' })
    );

    await waitFor(() =>
      expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
        turns: [],
        simulation: {
          instructions: null,
          scenario: null,
          min_turns: null,
          max_turns: 4,
        },
        expect: { goal: 'Get a refund', tool_calls: [LOOKUP, REFUND] },
        metrics: [],
      })
    );
  });

  it('hides the button on a trace with no tool calls', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [],
      per_turn: [[]],
      turns: 1,
    });

    render(
      <CopyToolCallsButton traceId="t-1" projectId="p-1" testId="test-1" />
    );

    await waitFor(() => expect(mockGetTraceToolCalls).toHaveBeenCalled());
    expect(
      screen.queryByRole('button', { name: 'Use these as expected tool calls' })
    ).not.toBeInTheDocument();
  });

  it('hides the button when the trace cannot be read', async () => {
    mockGetTraceToolCalls.mockRejectedValue(new Error('404'));

    render(
      <CopyToolCallsButton traceId="t-1" projectId="p-1" testId="test-1" />
    );

    await waitFor(() => expect(mockGetTraceToolCalls).toHaveBeenCalled());
    expect(
      screen.queryByRole('button', { name: 'Use these as expected tool calls' })
    ).not.toBeInTheDocument();
  });
});
