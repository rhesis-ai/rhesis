/* eslint-disable @typescript-eslint/no-explicit-any */
import React from 'react';
import { render, screen, fireEvent, waitFor } from '@/test-utils';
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
const mockAttach = jest.fn();
const mockDetach = jest.fn();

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
      attachMetric: (...args: any[]) => mockAttach(...args),
      detachMetric: (...args: any[]) => mockDetach(...args),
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
      requires_ground_truth: true,
    },
    sources: [
      { kind: 'test_set', id: 's1', name: 'Core' },
      { kind: 'test_set', id: 's2', name: 'Regression' },
    ],
  },
  {
    metric: { id: 'm-tone', name: 'Tone', description: 'Friendly replies.' },
    sources: [{ kind: 'test', id: 'test-1' }],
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
  mockAttach.mockReset().mockResolvedValue(undefined);
  mockDetach.mockReset().mockResolvedValue(undefined);
});

describe('TestConfigurationCard', () => {
  it.each(['one_message', 'given_history', 'history_then_simulation'])(
    'shows and edits the %s shape on every tab with no axe violations',
    async name => {
      const { container } = renderCard(SHAPES[name]);
      for (const tab of [
        'Messages',
        'Simulation',
        'Evaluation',
        'Parameters',
      ]) {
        openTab(tab);
        expect(await axe(container)).toHaveNoViolations();
      }
      startEditing();
      for (const tab of [
        'Messages',
        'Simulation',
        'Evaluation',
        'Parameters',
      ]) {
        openTab(tab);
        expect(await axe(container)).toHaveNoViolations();
      }
    }
  );

  it('shows written replies as history, without a turn or facet label', () => {
    renderCard(SHAPES.given_history);
    expect(screen.getAllByText('History, not sent')).toHaveLength(2);
    expect(screen.getAllByText('Written reply')).toHaveLength(2);
    expect(screen.queryByText(/turn|scripted|simulated/i)).toBeNull();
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
    expect(screen.getByText('Paris')).toBeVisible();
  });

  it('writes an edited expected response into the reply by place', async () => {
    renderCard(SHAPES.one_message);
    openTab('Evaluation');
    await screen.findByText('from the test set Core');
    startEditing();
    fireEvent.change(
      screen.getByRole('textbox', { name: /expected response to message 1/i }),
      { target: { value: 'Paris, France' } }
    );
    fireEvent.click(screen.getByRole('button', { name: /save/i }));
    await waitFor(() => expect(mockSave).toHaveBeenCalled());
    expect(mockSave.mock.calls[0][1].expect.replies).toEqual([
      { response: 'Paris, France' },
    ]);
  });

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
    await waitFor(() =>
      expect(mockDetach).toHaveBeenCalledWith('test-1', 'm-tone')
    );
    expect(mockAttach).not.toHaveBeenCalled();
  });

  it('shows a test metric pinned to one reply read-only', async () => {
    renderCard(SHAPES.metric_on_reply);
    openTab('Evaluation');
    expect(await screen.findAllByText('on reply 2')).not.toHaveLength(0);
    expect(screen.getAllByText('written for this test')).not.toHaveLength(0);
  });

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
