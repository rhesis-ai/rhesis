import React from 'react';
import { act, render, screen } from '@/test-utils';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import type { TestResultDetail } from '@/utils/api-client/interfaces/test-results';
import TestResultDrawer, { TEST_RESULT_DRAWER_TAB } from '../TestResultDrawer';

jest.mock('next-auth/react', () => ({
  useSession: () => ({ data: null, status: 'authenticated' }),
}));

let mockMayAnnotate = true;
jest.mock('@/components/common/Can', () => ({
  ...jest.requireActual('@/components/common/Can'),
  useCan: () => mockMayAnnotate,
}));

function mockStub() {
  return { __esModule: true, default: () => null };
}
jest.mock('../TestDetailHistoryTab', () => mockStub());
jest.mock('../TestDetailAnnotationsTab', () => mockStub());
jest.mock('../TestResultTags', () => mockStub());
jest.mock('@/components/tests/CopyToolCallsButton', () => mockStub());

let conversationProps: Record<string, unknown> = {};
jest.mock('../TestDetailConversationTab', () => ({
  __esModule: true,
  default: (props: Record<string, unknown>) => {
    conversationProps = props;
    return null;
  },
}));
let evaluationProps: Record<string, unknown> = {};
jest.mock('../TestDetailEvaluationTab', () => ({
  __esModule: true,
  default: (props: Record<string, unknown>) => {
    evaluationProps = props;
    return null;
  },
}));
jest.mock('@/components/tasks/TasksAndCommentsWrapper', () => ({
  TasksAndCommentsWrapper: () => {
    const [draft, setDraft] = jest
      .requireActual<typeof React>('react')
      .useState('');
    return (
      <input
        aria-label="Comment"
        value={draft}
        onChange={event => setDraft(event.target.value)}
      />
    );
  },
}));
jest.mock('@/app/(protected)/traces/components/TraceExplorer', () => ({
  __esModule: true,
  default: ({ traceId }: { traceId: string }) => <div>trace {traceId}</div>,
}));

const mockListTraces = jest.fn();
jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTelemetryClient: () => ({ listTraces: mockListTraces }),
    getTestResultsClient: () => ({
      getTestResult: () => new Promise(() => {}),
    }),
  })),
}));

const drawer = (id: string, initialTab?: number) => (
  <TestResultDrawer
    open
    onClose={jest.fn()}
    test={
      {
        id,
        test_id: 't',
        execution: 'ok',
        verdict: 'pass',
        test_output: { output: 'Hi' },
      } as unknown as TestResultDetail
    }
    testRunId="run"
    onTestResultUpdate={jest.fn()}
    currentUserId="u"
    currentUserName="User"
    initialTab={initialTab}
  />
);

beforeEach(() => {
  mockMayAnnotate = true;
  mockListTraces.mockReset();
  mockListTraces.mockResolvedValue({ traces: [] });
});

describe('TestResultDrawer', () => {
  it.each([true, false])(
    'offers to judge the result only to people who may annotate (%s)',
    mayAnnotate => {
      mockMayAnnotate = mayAnnotate;
      render(drawer('first'));

      const offered = [
        conversationProps.onOverrideVerdict,
        conversationProps.onConfirmAutomatedAnnotation,
        evaluationProps.onAnnotateMetric,
      ];
      expect(offered.map(Boolean)).toEqual(Array(3).fill(mayAnnotate));
    }
  );

  it('does not carry an unsent comment to the next trial', async () => {
    const { rerender } = render(drawer('first', TEST_RESULT_DRAWER_TAB.tasks));
    await userEvent.type(screen.getByLabelText('Comment'), 'Wrong');
    rerender(drawer('second', TEST_RESULT_DRAWER_TAB.tasks));

    expect(screen.getByLabelText('Comment')).toHaveValue('');
  });

  it('loads a trace again when the next trial was left before it loaded', async () => {
    mockListTraces.mockImplementation(({ test_result_id }) =>
      test_result_id === 'slow'
        ? new Promise(() => {})
        : Promise.resolve({
            traces: [{ trace_id: 'one', project_id: 'p', start_time: '2027' }],
          })
    );
    const tab = TEST_RESULT_DRAWER_TAB.traces;
    const { rerender } = render(drawer('first', tab));
    expect(await screen.findByText('trace one')).toBeInTheDocument();

    rerender(drawer('slow', tab));
    expect(screen.queryByText('trace one')).not.toBeInTheDocument();
    await act(async () => rerender(drawer('first', tab)));

    expect(await screen.findByText('trace one')).toBeInTheDocument();
    expect(mockListTraces).toHaveBeenCalledTimes(3);
  });
});
