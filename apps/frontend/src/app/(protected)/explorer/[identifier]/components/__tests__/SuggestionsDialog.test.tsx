import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import SuggestionsDialog from '../SuggestionsDialog';
import type {
  SuggestionPipelineEvent,
  SuggestionPipelineRequest,
} from '@/utils/api-client/interfaces/explorer';
import {
  STOP_REASON,
  type TestOutput,
} from '@/utils/api-client/interfaces/test-results';
import { MESSAGE_SOURCE } from '@/utils/api-client/interfaces/test-spec';

const mockSuggestionPipeline = jest.fn();
const mockCreateTest = jest.fn();
const mockShow = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getExplorerClient: () => ({
      suggestionPipeline: mockSuggestionPipeline,
      createTest: mockCreateTest,
    }),
  })),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow }),
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'token', user: { id: 'u' } },
    status: 'authenticated',
  }),
}));

// A plain table of the dialog's cells: the real grid renders no rows in jsdom.
jest.mock('@/components/common/BaseDataGrid', () => {
  return function MockBaseDataGrid({
    rows,
    columns,
    getRowId,
  }: {
    rows: Array<Record<string, unknown>>;
    columns: Array<{
      field: string;
      headerName?: string;
      valueGetter?: (value: unknown, row: Record<string, unknown>) => unknown;
      renderCell?: (params: {
        row: Record<string, unknown>;
        value: unknown;
      }) => React.ReactNode;
    }>;
    getRowId: (row: Record<string, unknown>) => string;
  }) {
    return (
      <table>
        <thead>
          <tr>
            {columns.map(column => (
              <th key={column.field}>{column.headerName || column.field}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(row => (
            <tr key={getRowId(row)}>
              {columns.map(column => {
                const value = column.valueGetter
                  ? column.valueGetter(undefined, row)
                  : row[column.field];
                return (
                  <td key={column.field}>
                    {column.renderCell
                      ? column.renderCell({ row, value })
                      : String(value ?? '')}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    );
  };
});

const QUESTION = {
  messages: [{ role: 'user' as const, content: 'How do I get a refund?' }],
};
const SIMULATED = {
  messages: [],
  simulation: { goal: 'Cancel a booking', max_messages: 4 },
  expect: {},
};

const EVENTS: SuggestionPipelineEvent[] = [
  { type: 'suggestion', index: 0, topic: 'Billing', spec: QUESTION },
  { type: 'suggestion', index: 1, topic: 'Billing', spec: SIMULATED },
  {
    type: 'play',
    index: 0,
    output: {
      messages: [
        {
          role: 'user',
          place: 0,
          source: MESSAGE_SOURCE.SCRIPT,
          content: 'How do I get a refund?',
        },
        {
          role: 'assistant',
          place: 0,
          source: MESSAGE_SOURCE.SCRIPT,
          content: 'Open Billing.',
        },
      ],
      stop_reason: STOP_REASON.SCRIPT_ENDED,
    } satisfies TestOutput,
    status: 'Pass',
    metrics: {},
    error: null,
  },
  {
    type: 'play',
    index: 1,
    output: null,
    status: 'Error',
    metrics: {},
    error: 'Endpoint timed out',
  },
  {
    type: 'suggestions_done',
    total: 2,
    diversity_order: null,
    diversity_scores: null,
  },
  { type: 'summary', total: 2 },
  { type: 'done' },
];

function streamEvents() {
  mockSuggestionPipeline.mockImplementation(
    async (
      _id: string,
      _body: SuggestionPipelineRequest,
      { onEvent }: { onEvent: (event: SuggestionPipelineEvent) => void }
    ) => {
      EVENTS.forEach(onEvent);
    }
  );
}

function renderDialog(
  overrides: Partial<React.ComponentProps<typeof SuggestionsDialog>> = {}
) {
  const onTestsAccepted = jest.fn().mockResolvedValue(undefined);
  const view = render(
    <SuggestionsDialog
      open
      onClose={jest.fn()}
      testSetId="set-1"
      topic="Billing"
      endpointId="endpoint-1"
      onTestsAccepted={onTestsAccepted}
      {...overrides}
    />
  );
  return { ...view, onTestsAccepted };
}

describe('SuggestionsDialog', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    streamEvents();
  });

  it('shows each suggestion with how it played on the endpoint', async () => {
    const { baseElement } = renderDialog();

    expect(
      await screen.findByText('How do I get a refund?')
    ).toBeInTheDocument();
    expect(screen.getByText('Cancel a booking')).toBeInTheDocument();
    expect(screen.getByText('1 message · Open Billing.')).toBeInTheDocument();
    expect(screen.getByText('Endpoint timed out')).toBeInTheDocument();
    expect(mockSuggestionPipeline).toHaveBeenCalledWith(
      'set-1',
      expect.objectContaining({ endpoint_id: 'endpoint-1', topic: 'Billing' }),
      expect.anything()
    );
    await waitFor(() =>
      expect(mockShow).toHaveBeenCalledWith(
        '1 suggestion could not be tried.',
        expect.anything()
      )
    );
    expect(await axe(baseElement)).toHaveNoViolations();
  });

  it('creates an accepted suggestion from its spec and hands back its id to run', async () => {
    mockCreateTest.mockResolvedValue({ id: 'new-1' });
    const { onTestsAccepted } = renderDialog();

    await screen.findByText('How do I get a refund?');
    fireEvent.click(
      screen.getAllByRole('button', {
        name: 'Accept, save and run this test',
      })[0]
    );

    await waitFor(() =>
      expect(mockCreateTest).toHaveBeenCalledWith(
        'set-1',
        expect.objectContaining({ ...QUESTION, topic: 'Billing' })
      )
    );
    await waitFor(() =>
      expect(onTestsAccepted).toHaveBeenCalledWith(['new-1'])
    );
  });

  it('keeps a suggestion accepted mid-stream out of the list', async () => {
    let finish: () => void = () => {};
    mockSuggestionPipeline.mockImplementation(
      async (
        _id: string,
        _body: SuggestionPipelineRequest,
        { onEvent }: { onEvent: (event: SuggestionPipelineEvent) => void }
      ) => {
        EVENTS.slice(0, 2).forEach(onEvent);
        await new Promise<void>(resolve => (finish = resolve));
        EVENTS.slice(2).forEach(onEvent);
      }
    );
    mockCreateTest.mockResolvedValue({ id: 'new-1' });
    const { onTestsAccepted } = renderDialog();

    await screen.findByText('How do I get a refund?');
    fireEvent.click(
      screen.getAllByRole('button', {
        name: 'Accept, save and run this test',
      })[0]
    );
    await waitFor(() =>
      expect(onTestsAccepted).toHaveBeenCalledWith(['new-1'])
    );
    expect(
      screen.queryByText('How do I get a refund?')
    ).not.toBeInTheDocument();

    finish();
    expect(await screen.findByText('Endpoint timed out')).toBeInTheDocument();
    expect(
      screen.queryByText('How do I get a refund?')
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText('1 message · Open Billing.')
    ).not.toBeInTheDocument();
  });

  it('accepts every suggestion into one run', async () => {
    mockCreateTest
      .mockResolvedValueOnce({ id: 'new-1' })
      .mockResolvedValueOnce({ id: 'new-2' });
    const { onTestsAccepted } = renderDialog();

    await screen.findByText('Cancel a booking');
    const acceptAll = screen.getByRole('button', { name: 'Accept all' });
    await waitFor(() => expect(acceptAll).toBeEnabled());
    fireEvent.click(acceptAll);

    await waitFor(() =>
      expect(onTestsAccepted).toHaveBeenCalledWith(['new-1', 'new-2'])
    );
    expect(mockCreateTest).toHaveBeenCalledWith(
      'set-1',
      expect.objectContaining({
        simulation: SIMULATED.simulation,
        topic: 'Billing',
      })
    );
  });

  it('asks for an endpoint before trying suggestions', async () => {
    renderDialog({ endpointId: null });
    expect(
      await screen.findByText(
        'Choose an endpoint in Explorer settings to try suggestions.'
      )
    ).toBeInTheDocument();
    expect(mockSuggestionPipeline).not.toHaveBeenCalled();
  });
});
