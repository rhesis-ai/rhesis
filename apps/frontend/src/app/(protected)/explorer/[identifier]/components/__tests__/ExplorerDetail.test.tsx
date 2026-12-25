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
import ExplorerDetail from '../ExplorerDetail';
import type {
  ExplorerResult,
  TestNode,
  Topic,
} from '@/utils/api-client/interfaces/explorer';

const mockExecuteTestSet = jest.fn();
const mockGetTestRun = jest.fn();
const mockCreateTest = jest.fn();
const mockGetTree = jest.fn();
const mockGetTopics = jest.fn();
const mockShow = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getExplorerClient: () => ({
      getExplorerSettings: jest.fn().mockResolvedValue({
        default_endpoint: { id: 'endpoint-1', name: 'Support REST' },
        metrics: [],
      }),
      getTree: mockGetTree,
      getTopics: mockGetTopics,
      createTest: mockCreateTest,
    }),
    getMetricsClient: () => ({
      getMetrics: jest.fn().mockResolvedValue({ data: [] }),
      getMetric: jest.fn(),
    }),
    getTestSetsClient: () => ({ executeTestSet: mockExecuteTestSet }),
    getTestRunsClient: () => ({ getTestRun: mockGetTestRun }),
  })),
}));

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/explorer/set-1',
}));

jest.mock('next-auth/react', () => ({
  useSession: () => ({
    data: { session_token: 'token', user: { id: 'u' } },
    status: 'authenticated',
  }),
}));

jest.mock('@/components/common/NotificationContext', () => ({
  useNotifications: () => ({ show: mockShow, close: jest.fn() }),
}));

jest.mock('@/components/common/Can', () => ({
  Can: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  useCan: () => true,
}));

jest.mock('@/hooks/useEndpoints', () => ({
  useEndpointOptions: () => ({
    options: [
      {
        endpointId: 'endpoint-1',
        endpointName: 'REST',
        projectId: 'p',
        projectName: 'Support',
        environment: 'development',
      },
    ],
    isLoading: false,
  }),
}));

jest.mock('@/app/(protected)/metrics/[identifier]/MetricDetailView', () => ({
  MetricDetailView: () => null,
}));

jest.mock('../ExplorerRunWatcher', () => ({
  __esModule: true,
  default: ({ run }: { run: { id: string } }) => (
    <span data-testid="watching">{run.id}</span>
  ),
}));

jest.mock('../ExplorerTestDrawer', () => ({
  __esModule: true,
  default: ({ open, testId }: { open: boolean; testId: string | null }) =>
    open ? <p>Editing {testId}</p> : null,
}));

jest.mock('../ExplorerResultDrawer', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('../SuggestionsDialog', () => ({
  __esModule: true,
  default: () => null,
}));

// A plain table of the grid's cells and toolbar: the real grid renders no rows in jsdom.
jest.mock('@/components/common/BaseDataGrid', () => {
  return function MockBaseDataGrid({
    rows,
    columns,
    getRowId,
    onRowClick,
    toolbarSlot: Toolbar,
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
    onRowClick?: (params: { row: Record<string, unknown> }) => void;
    toolbarSlot?: React.ComponentType;
  }) {
    return (
      <div>
        {Toolbar && <Toolbar />}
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
              <tr key={getRowId(row)} onClick={() => onRowClick?.({ row })}>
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
      </div>
    );
  };
});

function result(overrides: Partial<ExplorerResult> = {}): ExplorerResult {
  return {
    id: 'result',
    test_run_id: 'run-0',
    status: 'Pass',
    reply: null,
    sent_turns: 1,
    error: null,
    metrics: {},
    annotated: false,
    ...overrides,
  };
}

const QUESTION: TestNode = {
  id: 'one-turn',
  topic: 'Billing',
  is_topic_marker: false,
  spec: {
    messages: [{ role: 'user', content: 'How do I get a refund?' }],
    simulation: null,
    expect: {},
    metrics: [],
  },
  result: result({ reply: 'Open the Billing page.' }),
};
const CONVERSATION: TestNode = {
  id: 'conversation',
  topic: 'Billing › Refunds',
  is_topic_marker: false,
  spec: {
    messages: [
      { role: 'user', content: 'I was charged twice' },
      { role: 'assistant', content: 'Sorry to hear that.' },
      { role: 'user', content: 'Can you refund one?' },
    ],
    simulation: null,
    expect: {},
    metrics: [],
  },
  result: result({ status: 'Fail', reply: 'No.', sent_turns: 2 }),
};
const SIMULATED: TestNode = {
  id: 'simulated',
  topic: 'Other',
  is_topic_marker: false,
  spec: {
    messages: [],
    simulation: { goal: 'Cancel a booking', max_messages: 4 },
    expect: {},
    metrics: [],
  },
  result: null,
};
const TESTS = [QUESTION, CONVERSATION, SIMULATED];

function topic(path: string, parent: string | null = null): Topic {
  return {
    path,
    name: path.split(' › ').at(-1) ?? path,
    parent_path: parent,
    depth: parent ? 1 : 0,
    display_name: path,
    display_path: path,
    has_direct_tests: true,
    has_subtopics: false,
  } as Topic;
}
const TOPICS = [
  topic('Billing'),
  topic('Billing › Refunds', 'Billing'),
  topic('Other'),
];

function renderDetail() {
  return render(
    <ExplorerDetail
      tests={TESTS}
      topics={TOPICS}
      testSetName="Session"
      testSetId="set-1"
    />
  );
}

describe('ExplorerDetail', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockExecuteTestSet.mockResolvedValue({ test_run_id: 'run-1' });
    mockGetTestRun.mockResolvedValue({ id: 'run-1' });
    mockGetTree.mockResolvedValue(TESTS);
    mockGetTopics.mockResolvedValue(TOPICS);
  });

  it('shows a one-message, a longer and a simulation test with their results', async () => {
    const { container } = renderDetail();

    const oneTurn = screen.getByText('How do I get a refund?').closest('tr');
    const conversation = screen.getByText('I was charged twice').closest('tr');
    const simulated = screen.getByText('Cancel a booking').closest('tr');
    if (!oneTurn || !conversation || !simulated) throw new Error('no rows');

    expect(
      within(oneTurn).getByText('1 message · Open the Billing page.')
    ).toBeInTheDocument();
    expect(within(oneTurn).getByText('1 message')).toBeInTheDocument();
    expect(within(conversation).getByText('2 messages')).toBeInTheDocument();
    expect(within(conversation).getByText('History')).toBeInTheDocument();
    expect(
      within(conversation).getByText('2 messages · No.')
    ).toBeInTheDocument();
    expect(within(simulated).getByText('Simulation')).toBeInTheDocument();
    expect(within(simulated).getByText('Not run')).toBeInTheDocument();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('nests subtopics under their topic with a pass rate', () => {
    renderDetail();
    expect(screen.getByLabelText('Pass rate 50%')).toBeInTheDocument();
  });

  it('runs the topic picked in the tree with its subtopics and links the run', async () => {
    renderDetail();
    fireEvent.click(screen.getByText('Billing'));
    await screen.findByText('Support › REST');
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));

    await waitFor(() =>
      expect(mockExecuteTestSet).toHaveBeenCalledWith('set-1', 'endpoint-1', {
        test_ids: ['one-turn', 'conversation'],
      })
    );
    expect(await screen.findByTestId('watching')).toHaveTextContent('run-1');
    expect(screen.getByText('Running 2 tests.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View run' })).toHaveAttribute(
      'href',
      '/test-runs/run-1?density=detail'
    );
    expect(screen.getAllByText('Running…')).toHaveLength(1);
    expect(mockShow).not.toHaveBeenCalled();
  });

  it('runs every test when nothing is picked', async () => {
    renderDetail();
    await screen.findByText('Support › REST');
    fireEvent.click(screen.getByRole('button', { name: 'Run' }));
    await waitFor(() =>
      expect(mockExecuteTestSet).toHaveBeenCalledWith('set-1', 'endpoint-1', {
        test_ids: ['one-turn', 'conversation', 'simulated'],
      })
    );
  });

  it('opens a test in the drawer from its row', () => {
    renderDetail();
    fireEvent.click(screen.getByText('Cancel a booking'));
    expect(screen.getByText('Editing simulated')).toBeInTheDocument();
  });
});
