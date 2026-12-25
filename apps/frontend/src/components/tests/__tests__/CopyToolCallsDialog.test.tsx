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
      messages: [{ role: 'user', content: 'Where is my order?' }],
      expect: { replies: [{ tool_calls: [{ name: 'old' }] }] },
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
        messages: [{ role: 'user', content: 'Where is my order?', files: [] }],
        simulation: null,
        expect: { replies: [{ tool_calls: [LOOKUP, REFUND] }] },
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
        messages: [{ role: 'user', content: 'First' }],
        expect: {},
        metrics: [],
      })
      .mockResolvedValue({
        id: 'test-1',
        messages: [{ role: 'user', content: 'Edited' }],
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
        messages: [{ role: 'user', content: 'Edited', files: [] }],
        simulation: null,
        expect: { replies: [{ tool_calls: [LOOKUP] }] },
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
      messages: [{ role: 'user', content: 'Where is my order?' }],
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
        messages: [{ role: 'user', content: 'Where is my order?', files: [] }],
        simulation: null,
        expect: { replies: [{ tool_calls: [{ name: 'lookup_order' }] }] },
        metrics: [],
      })
    );
  });

  it('replaces the calls reply by reply on a test without a simulation', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [LOOKUP, REFUND],
      per_turn: [[LOOKUP], [], [REFUND]],
      turns: 3,
    });
    mockGetTest.mockResolvedValue({
      id: 'test-1',
      messages: [
        { role: 'user', content: 'Hi' },
        { role: 'assistant', content: 'Hello' },
        { role: 'user', content: 'My order?' },
        { role: 'user', content: 'Refund it' },
      ],
      expect: { tool_calls: [{ name: 'old' }] },
      metrics: [],
    });

    const dialog = await open();
    expect(
      await within(dialog).findByRole('list', {
        name: 'From this trace, reply 3',
      })
    ).toHaveTextContent('issue_refund');
    expect(
      within(dialog).getByRole('list', {
        name: "The test's current calls, the whole test",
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
        messages: [
          { role: 'user', content: 'Hi', files: [] },
          { role: 'assistant', content: 'Hello' },
          { role: 'user', content: 'My order?', files: [] },
          { role: 'user', content: 'Refund it', files: [] },
        ],
        simulation: null,
        expect: {
          replies: [{}, { tool_calls: [] }, { tool_calls: [REFUND] }],
        },
        metrics: [],
      })
    );
  });

  it('puts the whole run on the whole test when it has a simulation', async () => {
    mockGetTraceToolCalls.mockResolvedValue({
      tool_calls: [LOOKUP, REFUND],
      per_turn: [[LOOKUP], [REFUND]],
      turns: 2,
    });
    mockGetTest.mockResolvedValue({
      id: 'test-1',
      messages: [],
      simulation: { goal: 'Get a refund', max_messages: 4 },
      expect: {},
      metrics: [],
    });

    const dialog = await open();
    await within(dialog).findByRole('group', { name: 'From this trace' });
    fireEvent.click(
      within(dialog).getByRole('button', { name: 'Save as expected calls' })
    );

    await waitFor(() =>
      expect(mockUpdateTest).toHaveBeenCalledWith('test-1', {
        messages: [],
        simulation: {
          goal: 'Get a refund',
          restrictions: null,
          scenario: null,
          instructions: null,
          min_messages: null,
          max_messages: 4,
        },
        expect: { tool_calls: [LOOKUP, REFUND] },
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
