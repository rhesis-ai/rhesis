import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import SelectMetricsDialog from '../SelectMetricsDialog';
import { MetricsClient } from '@/utils/api-client/metrics-client';

jest.mock('@/utils/api-client/metrics-client');
jest.mock('@/hooks/useLookups', () => ({
  useMetricTargets: () => ({
    data: [
      { on: 'turn', label: 'Each turn', description: '', per_span: false },
      {
        on: 'conversation',
        label: 'The conversation',
        description: '',
        per_span: false,
      },
      {
        on: 'tool_call',
        label: 'Each tool call',
        description: '',
        per_span: true,
      },
    ],
  }),
}));

// A stable (module-level) reference avoids re-triggering the useCallback/useEffect
// cycle that would happen with a default `[]` created on each render.
const STABLE_EMPTY_IDS: never[] = [];

function makeMetric(overrides: Record<string, unknown> = {}) {
  return {
    id: 'metric-1',
    name: 'Accuracy',
    description: 'Measures accuracy of responses',
    backend_type: { type_value: 'llm_judge' },
    metric_type: null,
    config: { target: { on: 'turn' } },
    score_type: 'binary',
    ...overrides,
  };
}

let mockGetAllMetrics: jest.Mock;

beforeEach(() => {
  mockGetAllMetrics = jest.fn().mockResolvedValue([]);
  (MetricsClient as jest.Mock).mockImplementation(() => ({
    getAllMetrics: mockGetAllMetrics,
  }));
});

afterEach(() => {
  jest.clearAllMocks();
});

function renderDialog(
  props: Partial<React.ComponentProps<typeof SelectMetricsDialog>> = {}
) {
  const defaults = {
    open: true,
    onClose: jest.fn(),
    onSelect: jest.fn(),
    excludeMetricIds: STABLE_EMPTY_IDS,
  };
  return render(<SelectMetricsDialog {...defaults} {...props} />);
}

describe('SelectMetricsDialog', () => {
  it('shows a loading indicator while fetching metrics', async () => {
    mockGetAllMetrics.mockImplementation(() => new Promise(() => {}));
    renderDialog();
    await screen.findByText(/loading metrics/i);
  });

  it('renders the dialog title', async () => {
    renderDialog();
    await screen.findByRole('dialog');
    expect(screen.getByText('Add Metric')).toBeInTheDocument();
  });

  it('renders a custom title when provided', async () => {
    renderDialog({ title: 'Pick a Metric' });
    await screen.findByRole('dialog');
    expect(screen.getByText('Pick a Metric')).toBeInTheDocument();
  });

  it('fetches once while open, though the excluded ids arrive as a new array', async () => {
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'm-1', name: 'Coherence' }),
      makeMetric({ id: 'm-2', name: 'Relevance' }),
    ]);
    const { rerender } = renderDialog({ excludeMetricIds: [] });
    await screen.findByText('Coherence');

    rerender(
      <SelectMetricsDialog
        open
        onClose={jest.fn()}
        onSelect={jest.fn()}
        excludeMetricIds={['m-1'] as never[]}
      />
    );

    await waitFor(() =>
      expect(screen.queryByText('Coherence')).not.toBeInTheDocument()
    );
    expect(screen.getByText('Relevance')).toBeInTheDocument();
    expect(mockGetAllMetrics).toHaveBeenCalledTimes(1);
  });

  it('shows "No metrics available" when the API returns an empty list', async () => {
    mockGetAllMetrics.mockResolvedValue([]);
    renderDialog();
    await screen.findByText(/no metrics available/i);
  });

  it('renders a list of metrics after loading', async () => {
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'm-1', name: 'Coherence' }),
      makeMetric({ id: 'm-2', name: 'Relevance' }),
    ]);
    renderDialog();
    await screen.findByText('Coherence');
    expect(screen.getByText('Relevance')).toBeInTheDocument();
  });

  it('excludes already-selected metrics from the list', async () => {
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'excluded-id', name: 'Already Added' }),
      makeMetric({ id: 'available-id', name: 'Available Metric' }),
    ]);
    renderDialog({ excludeMetricIds: ['excluded-id' as never] });
    await screen.findByText('Available Metric');
    expect(screen.queryByText('Already Added')).not.toBeInTheDocument();
  });

  it('shows an error message when the fetch fails', async () => {
    mockGetAllMetrics.mockRejectedValue(
      new Error('API error: 500 - Server error')
    );
    renderDialog();
    await screen.findByText(/API error: 500 - Server error/i);
  });

  it('filters metrics by search query (name match)', async () => {
    const user = userEvent.setup();
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'm-1', name: 'Coherence' }),
      makeMetric({ id: 'm-2', name: 'Relevance' }),
    ]);
    renderDialog();
    await screen.findByText('Coherence');

    await user.type(screen.getByPlaceholderText(/search metrics/i), 'coh');

    expect(screen.queryByText('Relevance')).not.toBeInTheDocument();
    expect(screen.getByText('Coherence')).toBeInTheDocument();
  });

  it('filters metrics by search query (description match)', async () => {
    const user = userEvent.setup();
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'm-1', name: 'Alpha', description: 'judges fluency' }),
      makeMetric({ id: 'm-2', name: 'Beta', description: 'checks safety' }),
    ]);
    renderDialog();
    await screen.findByText('Alpha');

    await user.type(screen.getByPlaceholderText(/search metrics/i), 'safety');

    expect(screen.queryByText('Alpha')).not.toBeInTheDocument();
    expect(screen.getByText('Beta')).toBeInTheDocument();
  });

  it('shows "No metrics match your search" when search yields no results', async () => {
    const user = userEvent.setup();
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'm-1', name: 'Coherence' }),
    ]);
    renderDialog();
    await screen.findByText('Coherence');

    await user.type(
      screen.getByPlaceholderText(/search metrics/i),
      'zzznomatch'
    );

    await screen.findByText(/no metrics match your search/i);
  });

  it('calls onSelect with the metric id and closes when a metric is clicked', async () => {
    const user = userEvent.setup();
    const onSelect = jest.fn();
    const onClose = jest.fn();
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({
        id: 'metric-abc',
        name: 'Precision',
        supported_targets: ['turn', 'retrieval'],
        config: { target: { on: 'turn' } },
      }),
    ]);
    renderDialog({ onSelect, onClose });
    await screen.findByText('Precision');

    await user.click(screen.getByText('Precision'));

    expect(onSelect).toHaveBeenCalledWith({
      id: 'metric-abc',
      name: 'Precision',
      supportedTargets: ['turn', 'retrieval'],
      savedTarget: 'turn',
    });
    expect(onClose).toHaveBeenCalled();
  });

  it('calls onClose when Cancel is clicked without selecting', async () => {
    const user = userEvent.setup();
    const onSelect = jest.fn();
    const onClose = jest.fn();
    renderDialog({ onSelect, onClose });
    await screen.findByRole('dialog');

    await user.click(screen.getByRole('button', { name: /cancel/i }));

    expect(onClose).toHaveBeenCalled();
    expect(onSelect).not.toHaveBeenCalled();
  });

  it('leaves conversation metrics out for a single-turn test set', async () => {
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'm-1', name: 'Turn Metric' }),
      makeMetric({
        id: 'm-2',
        name: 'Conversation Metric',
        config: { target: { on: 'conversation' } },
      }),
      makeMetric({
        id: 'm-3',
        name: 'Tool Metric',
        config: { target: { on: 'tool_call', name: 'search' } },
      }),
    ]);
    renderDialog({ testType: 'Single-Turn' });
    await screen.findByText('Turn Metric');
    expect(screen.getByText('Tool Metric')).toBeInTheDocument();
    expect(screen.queryByText('Conversation Metric')).not.toBeInTheDocument();
  });

  it('shows every metric for a multi-turn test set', async () => {
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({ id: 'm-1', name: 'Turn Metric' }),
      makeMetric({
        id: 'm-2',
        name: 'Conversation Metric',
        config: { target: { on: 'conversation' } },
      }),
    ]);
    renderDialog({ testType: 'Multi-Turn' });
    await screen.findByText('Turn Metric');
    expect(screen.getByText('Conversation Metric')).toBeInTheDocument();
  });

  it('labels each metric with its target from the registry', async () => {
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({
        id: 'm-1',
        name: 'Tool Metric',
        config: { target: { on: 'tool_call', name: 'search' } },
      }),
    ]);
    renderDialog();
    await screen.findByText('Tool Metric');
    expect(screen.getByText('Each tool call (search)')).toBeInTheDocument();
  });

  it('filters metrics by backend pill selection', async () => {
    const user = userEvent.setup();
    mockGetAllMetrics.mockResolvedValue([
      makeMetric({
        id: 'm-1',
        name: 'Custom Metric',
        backend_type: { type_value: 'custom' },
      }),
      makeMetric({
        id: 'm-2',
        name: 'DeepEval Metric',
        backend_type: { type_value: 'deepeval' },
      }),
    ]);
    renderDialog({ variant: 'drawer' });
    await screen.findByText('Custom Metric');
    expect(screen.getByText('DeepEval Metric')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^custom$/i }));

    expect(screen.getByText('Custom Metric')).toBeInTheDocument();
    expect(screen.queryByText('DeepEval Metric')).not.toBeInTheDocument();
  });

  it('fetches metrics when the dialog opens (open=true)', async () => {
    mockGetAllMetrics.mockResolvedValue([]);
    renderDialog({ open: true });
    await waitFor(() => {
      expect(mockGetAllMetrics).toHaveBeenCalledTimes(1);
    });
  });

  it('does not fetch metrics when dialog is closed', () => {
    renderDialog({ open: false });
    expect(mockGetAllMetrics).not.toHaveBeenCalled();
  });
});
