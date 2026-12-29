import React from 'react';
import {
  fireEvent,
  render as baseRender,
  screen,
  waitFor,
} from '@testing-library/react';
import '@testing-library/jest-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { axe } from 'jest-axe';
import RescoreTracesDrawer from '../RescoreTracesDrawer';

const mockRescore = jest.fn();
const mockGetJob = jest.fn();

jest.mock('@/hooks/useUserSettings', () => ({
  useUserSettings: () => ({ data: undefined }),
}));

jest.mock('@/hooks/useModels', () => ({
  useModels: () => ({
    data: [
      {
        id: 'model-judge',
        name: 'Strict judge',
        model_name: 'gpt-4.1',
        status: { name: 'Available' },
      },
    ],
    isLoading: false,
  }),
}));

jest.mock('@/hooks/useIsAuthenticated', () => ({
  useIsAuthenticated: () => true,
}));

const mockCancelJob = jest.fn();

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTelemetryClient: () => ({ rescoreTraces: mockRescore }),
    getJobsClient: () => ({ getJob: mockGetJob, cancelJob: mockCancelJob }),
  })),
}));

// The picker is its own component with its own tests; here it only has to open.
jest.mock('@/components/common/SelectMetricsDialog', () => ({
  __esModule: true,
  default: ({
    open,
    onSelect,
  }: {
    open: boolean;
    onSelect: (m: { id: string; name: string }) => void;
  }) =>
    open ? (
      <button onClick={() => onSelect({ id: 'm-3', name: 'Groundedness' })}>
        Pick Groundedness
      </button>
    ) : null,
}));

// The strip is a canvas, so its cells are also written out for the tests to read.
jest.mock(
  '@/app/(protected)/test-runs/[identifier]/components/summary/VerdictStrip',
  () => {
    const { default: Strip } = jest.requireActual(
      '@/app/(protected)/test-runs/[identifier]/components/summary/VerdictStrip'
    );
    return {
      __esModule: true,
      default: (props: { cellsAt: (t: number) => string[] }) => (
        <>
          <Strip {...props} />
          <span data-testid="cells" hidden>
            {props.cellsAt(0).join(' ')}
          </span>
        </>
      ),
    };
  }
);

/** How many cells of each state the strip at `index` shows. */
function cellCounts(index: number): Record<string, number> {
  const counts: Record<string, number> = {};
  const cells = screen.getAllByTestId('cells')[index].textContent ?? '';
  for (const cell of cells.split(' ')) counts[cell] = (counts[cell] ?? 0) + 1;
  return counts;
}

const REQUEST = { project_id: 'p-1', environment: 'production' };
const COUNTS = {
  traces: 40,
  matched: 40,
  turns: 52,
  conversations: 6,
  metrics: [
    { id: 'm-1', name: 'Answer Relevancy' },
    { id: 'm-2', name: 'Tone' },
  ],
  job_id: null,
  task_id: null,
  test_run_id: null,
  running_job_id: null,
};

function job(overrides: Record<string, unknown>) {
  return {
    id: 'job-1',
    job_type: 'execute_test_run',
    status: 'running',
    attempt: 0,
    created_at: '',
    updated_at: '',
    is_terminal: false,
    progress_current: 12,
    progress_total: 40,
    ...overrides,
  };
}

function render(onFinished = jest.fn(), props: Record<string, unknown> = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const onScopeChange = jest.fn();
  const view = baseRender(
    <QueryClientProvider client={client}>
      <RescoreTracesDrawer
        open
        onClose={jest.fn()}
        request={REQUEST}
        scopeNote="Uses the project, environment and time range filters."
        scope="filters"
        onScopeChange={onScopeChange}
        selectedCount={0}
        onFinished={onFinished}
        {...props}
      />
    </QueryClientProvider>
  );
  return { ...view, onFinished, onScopeChange };
}

beforeEach(() => {
  mockRescore.mockReset();
  mockGetJob.mockReset();
  mockCancelJob.mockReset();
});

/** The dry run counts; the real request queues job-1. */
function queuesJob() {
  mockRescore.mockImplementation(async (request: { dry_run: boolean }) =>
    request.dry_run
      ? COUNTS
      : { ...COUNTS, job_id: 'job-1', task_id: 't-1', test_run_id: 'run-9' }
  );
}

/** Confirms once the dry run's counts are shown. */
async function confirm() {
  await screen.findByText(/will be judged again/);
  fireEvent.click(screen.getByRole('button', { name: 'Re-score' }));
}

describe('RescoreTracesDrawer', () => {
  it("warns about a metric the person adds, not only the project's own", async () => {
    // The warning has to follow the chosen list, or it answers a question nobody asked.
    mockRescore.mockImplementation(
      async (request: { metric_ids?: string[] }) =>
        request.metric_ids?.includes('m-3')
          ? {
              ...COUNTS,
              warnings: [
                'Groundedness needs a reference answer to compare against.',
              ],
            }
          : COUNTS
    );
    render();

    expect(await screen.findByText('Tone')).toBeInTheDocument();
    expect(
      screen.queryByText(/needs a reference answer/i)
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Add metric' }));
    fireEvent.click(screen.getByRole('button', { name: 'Pick Groundedness' }));

    expect(
      await screen.findByText(/Groundedness needs a reference answer/i)
    ).toBeInTheDocument();
  });

  it('warns when a metric cannot be fed by a stored trace, without refusing it', async () => {
    mockRescore.mockResolvedValue({
      ...COUNTS,
      warnings: ['Exactness needs a reference answer to compare against.'],
    });
    render();

    expect(
      await screen.findByText(/Exactness needs a reference answer/i)
    ).toBeInTheDocument();
    // A warning, not a refusal.
    expect(screen.getByRole('button', { name: 'Re-score' })).toBeEnabled();
  });

  it('shows no warning banner when every metric fits', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    render();

    expect(await screen.findByText('Tone')).toBeInTheDocument();
    expect(
      screen.queryByText(/may not judge much here/i)
    ).not.toBeInTheDocument();
  });

  it('lets a project with no trace metrics of its own add one', async () => {
    // Such a project counts its traces and offers the picker: refusing the dry run would
    // shut the one feature that lets it judge traces it has never scored.
    mockRescore.mockResolvedValue({ ...COUNTS, metrics: [] });
    render();

    expect(await screen.findByText(/No metrics chosen/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Re-score' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Add metric' }));
    fireEvent.click(screen.getByRole('button', { name: 'Pick Groundedness' }));

    expect(screen.queryByText(/No metrics chosen/i)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Re-score' })).toBeEnabled();
  });

  it('shows the dry run counts first and changes nothing', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    const { container } = render();

    expect(
      await screen.findByText(
        /40 traces \(52 messages, 6 conversations\) will be judged again with the metrics below/
      )
    ).toBeInTheDocument();
    expect(screen.getByText('Answer Relevancy')).toBeInTheDocument();
    expect(screen.getByText('Tone')).toBeInTheDocument();
    expect(mockRescore).toHaveBeenCalledTimes(1);
    expect(mockRescore).toHaveBeenCalledWith({ ...REQUEST, dry_run: true });
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('then queues the job and shows its progress', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(job({}));
    const { container } = render();

    await confirm();

    expect(await screen.findByText('Finished 12 of 40')).toBeInTheDocument();
    expect(
      screen.getByRole('img', {
        name: 'Answer Relevancy: 0 of 40 traces judged, 0 passed, 0 failed',
      })
    ).toBeInTheDocument();
    expect(mockRescore).toHaveBeenLastCalledWith({
      ...REQUEST,
      metric_ids: ['m-1', 'm-2'],
      dry_run: false,
    });
    expect(mockGetJob).toHaveBeenCalledWith('job-1');
    expect(screen.queryByRole('button', { name: 'Re-score' })).toBeNull();
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('re-scores only the metrics left in the list', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(job({}));
    const { container } = render();

    fireEvent.click(await screen.findByRole('button', { name: 'Remove Tone' }));
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
    await confirm();

    await waitFor(() =>
      expect(mockRescore).toHaveBeenLastCalledWith({
        ...REQUEST,
        metric_ids: ['m-1'],
        dry_run: false,
      })
    );
  });

  it('judges with the model picked, else the default', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(job({}));
    const { container } = render();

    const picker = await screen.findByRole('combobox', {
      name: /evaluation model/i,
    });
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
    fireEvent.mouseDown(picker);
    fireEvent.click(
      await screen.findByRole('option', { name: /strict judge/i })
    );
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
    await confirm();

    await waitFor(() =>
      expect(mockRescore).toHaveBeenLastCalledWith({
        ...REQUEST,
        metric_ids: ['m-1', 'm-2'],
        evaluation_model_id: 'model-judge',
        dry_run: false,
      })
    );
  });

  it('judges with a metric the project does not own', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(job({}));
    render();

    fireEvent.click(await screen.findByRole('button', { name: 'Add metric' }));
    fireEvent.click(screen.getByRole('button', { name: 'Pick Groundedness' }));
    expect(screen.getByText('Groundedness')).toBeInTheDocument();
    await confirm();

    await waitFor(() =>
      expect(mockRescore).toHaveBeenLastCalledWith({
        ...REQUEST,
        metric_ids: ['m-1', 'm-2', 'm-3'],
        dry_run: false,
      })
    );
  });

  it('needs at least one metric', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    render();

    fireEvent.click(
      await screen.findByRole('button', { name: 'Remove Answer Relevancy' })
    );
    fireEvent.click(screen.getByRole('button', { name: 'Remove Tone' }));

    expect(screen.getByRole('button', { name: 'Re-score' })).toBeDisabled();
  });

  it('says when the job finished, links its run and reads the results again', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({
        status: 'completed',
        is_terminal: true,
        progress_current: 40,
        job_metadata: { rescored: 40, failed: 0, metric_counts: {} },
      })
    );
    const { onFinished, container } = render();

    await confirm();

    expect(await screen.findByText('Re-scored 40 traces.')).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Open the re-score run' })
    ).toHaveAttribute('href', '/test-runs/run-9');
    await waitFor(() => expect(onFinished).toHaveBeenCalledTimes(1));
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('shows why a job stopped', async () => {
    queuesJob();
    const stopped =
      'Stopped after 12 of 40 traces: the organization reached its model token limit.';
    mockGetJob.mockResolvedValue(
      job({ status: 'failed', is_terminal: true, error_message: stopped })
    );
    render();

    await confirm();

    expect(await screen.findByText(stopped)).toBeInTheDocument();
  });

  it('cannot start when no trace matches', async () => {
    mockRescore.mockResolvedValue({ ...COUNTS, traces: 0, turns: 0 });
    render();

    expect(
      await screen.findByText('No stored traces match.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Re-score' })).toBeDisabled();
  });
  it('says the newest of how many matching traces it covers', async () => {
    mockRescore.mockResolvedValue({ ...COUNTS, traces: 500, matched: 812 });
    render();

    expect(
      await screen.findByText(/The newest 500 of 812 matching traces/)
    ).toBeInTheDocument();
  });

  it('says the old results stay', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    render();

    expect(
      await screen.findByText(/the stored results stay to compare with/)
    ).toBeInTheDocument();
  });

  it("re-scores a test run by its tests' own metrics", async () => {
    const request = { project_id: 'p-1', test_run_id: 'run-1' };
    mockRescore.mockImplementation(async (body: { dry_run: boolean }) => ({
      ...COUNTS,
      metrics: [],
      ...(!body.dry_run && { job_id: 'job-1', test_run_id: 'run-9' }),
    }));
    mockGetJob.mockResolvedValue(
      job({ status: 'completed', is_terminal: true, progress_current: 40 })
    );
    // The page's scope only picks production traces.
    render(jest.fn(), { request, scope: 'everything' });

    expect(
      await screen.findByText(
        /This test run's 40 results .* by the metrics that judge its tests/
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add metric' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'These filters' })).toBeNull();
    await confirm();

    expect(
      await screen.findByText('The re-score finished.')
    ).toBeInTheDocument();
    expect(mockRescore).toHaveBeenLastCalledWith({
      ...request,
      dry_run: false,
    });
  });

  it('counts down from the request before the job starts', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({ status: 'queued', progress_current: null, progress_total: null })
    );
    render();

    await confirm();

    expect(await screen.findByText('Finished 0 of 40')).toBeInTheDocument();
  });

  it('shows an error reading the job', async () => {
    queuesJob();
    mockGetJob.mockRejectedValue(
      new Error('API error: 500 - Job lookup failed')
    );
    render();

    await confirm();

    expect(await screen.findByText('Job lookup failed')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /traces judged/ })).toBeNull();
  });

  it('picks up a re-score already running instead of offering a second', async () => {
    mockRescore.mockResolvedValue({ ...COUNTS, running_job_id: 'job-9' });
    mockGetJob.mockResolvedValue(
      job({
        id: 'job-9',
        entity_type: 'TestRun',
        entity_id: 'run-7',
        progress_current: 30,
        // Queued with a metric the project no longer lists.
        job_metadata: { metrics: ['Groundedness'] },
      })
    );
    const { container } = render();

    expect(await screen.findByText('Already re-scoring')).toBeInTheDocument();
    expect(await screen.findByText('Finished 30 of 40')).toBeInTheDocument();
    expect(mockGetJob).toHaveBeenCalledWith('job-9');
    // The strips follow the running job, not what the dry run would offer now.
    expect(
      screen.getByRole('img', { name: /^Groundedness: / })
    ).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /^Tone: / })).toBeNull();
    expect(
      screen.getByRole('link', { name: 'Open the re-score run' })
    ).toHaveAttribute('href', '/test-runs/run-7');
    // No second re-score on offer, and nothing to start.
    expect(screen.queryByRole('button', { name: 'Re-score' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add metric' })).toBeNull();
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('stops a running re-score', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(job({}));
    mockCancelJob.mockResolvedValue(job({ status: 'cancelling' }));
    render();

    await confirm();
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));

    await waitFor(() => expect(mockCancelJob).toHaveBeenCalledWith('job-1'));
  });

  it('offers no Stop once the job is done', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({
        status: 'completed',
        is_terminal: true,
        progress_current: 40,
        job_metadata: { rescored: 40, failed: 0, metric_counts: {} },
      })
    );
    render();

    await confirm();

    expect(await screen.findByText('Re-scored 40 traces.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
  });

  it('gives each metric its own verdicts', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({
        progress_current: 20,
        job_metadata: {
          rescored: 20,
          failed: 0,
          metric_counts: {
            Tone: { passed: 14, failed: 6 },
            'Answer Relevancy': { passed: 20, failed: 0 },
          },
        },
      })
    );
    render();

    await confirm();

    expect(
      await screen.findByRole('img', {
        name: 'Tone: 20 of 40 traces judged, 14 passed, 6 failed',
      })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('img', {
        name: 'Answer Relevancy: 20 of 40 traces judged, 20 passed, 0 failed',
      })
    ).toBeInTheDocument();
  });

  it('shows the traces a metric errored on or had nothing to judge on', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({
        status: 'completed',
        is_terminal: true,
        progress_current: 40,
        job_metadata: {
          rescored: 40,
          failed: 0,
          metric_counts: {
            Tone: { passed: 30, failed: 5, error: 2, not_applicable: 3 },
            // Saved before errored and not applicable traces were counted.
            'Answer Relevancy': { passed: 34, failed: 4 },
          },
        },
      })
    );
    render();

    await confirm();

    expect(
      await screen.findByText('35 judged, 2 errored, 3 not applicable')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('img', {
        name: 'Tone: 35 of 40 traces judged, 30 passed, 5 failed, 2 errored, 3 not applicable',
      })
    ).toBeInTheDocument();
    expect(cellCounts(1)).toEqual({ passed: 30, failed: 5, error: 2, na: 3 });
    expect(screen.getByText('38 judged')).toBeInTheDocument();
    expect(
      screen.getByRole('img', {
        name: 'Answer Relevancy: 38 of 40 traces judged, 34 passed, 4 failed',
      })
    ).toBeInTheDocument();
    expect(cellCounts(0)).toEqual({ passed: 34, failed: 4, pending: 2 });
  });

  it('shows the traces a metric finished on without a verdict', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({
        status: 'completed',
        is_terminal: true,
        progress_current: 40,
        job_metadata: {
          rescored: 40,
          failed: 0,
          metric_counts: {
            Tone: {
              passed: 30,
              failed: 5,
              error: 0,
              not_applicable: 0,
              inconclusive: 5,
            },
            'Answer Relevancy': {
              passed: 20,
              failed: 10,
              error: 4,
              not_applicable: 3,
              inconclusive: 3,
            },
          },
        },
      })
    );
    const { container } = render();

    await confirm();

    expect(
      await screen.findByText('35 judged, 5 no verdict')
    ).toBeInTheDocument();
    // Some of the 40 were not judged, so the top line doesn't say they were.
    expect(screen.getByText('Finished 40 of 40')).toBeInTheDocument();
    expect(screen.queryByText(/^Judged/)).toBeNull();
    expect(
      screen.getByRole('img', {
        name: 'Tone: 35 of 40 traces judged, 30 passed, 5 failed, 5 no verdict',
      })
    ).toBeInTheDocument();
    expect(cellCounts(1)).toEqual({ passed: 30, failed: 5, scored: 5 });
    expect(
      screen.getByText('30 judged, 4 errored, 3 not applicable, 3 no verdict')
    ).toBeInTheDocument();
    expect(cellCounts(0)).toEqual({
      passed: 20,
      failed: 10,
      error: 4,
      na: 3,
      scored: 3,
    });
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('keeps the traces a running or stopped job never reached pending', async () => {
    queuesJob();
    const metadata = {
      rescored: 10,
      failed: 0,
      metric_counts: { Tone: { passed: 6, failed: 2, inconclusive: 2 } },
    };
    mockGetJob.mockResolvedValue(
      job({ progress_current: 10, job_metadata: metadata })
    );
    const { unmount } = render();
    await confirm();

    expect(await screen.findByText('Finished 10 of 40')).toBeInTheDocument();
    expect(cellCounts(1)).toEqual({
      passed: 6,
      failed: 2,
      scored: 2,
      evaluating: 5,
      pending: 25,
    });
    unmount();

    mockGetJob.mockResolvedValue(
      job({
        status: 'cancelled',
        is_terminal: true,
        progress_current: 10,
        job_metadata: metadata,
      })
    );
    render();
    await confirm();

    expect(await screen.findByText('Finished 10 of 40')).toBeInTheDocument();
    expect(cellCounts(1)).toEqual({
      passed: 6,
      failed: 2,
      scored: 2,
      pending: 30,
    });
  });

  it('warns before judging the whole project, and says so on the button', async () => {
    mockRescore.mockResolvedValue({ ...COUNTS, traces: 500, matched: 12480 });
    const { container } = render(jest.fn(), { scope: 'everything' });

    expect(
      await screen.findByText('This covers the whole project')
    ).toBeInTheDocument();
    expect(
      screen.getByText(/12480 traces match, and the newest 500 of them/)
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Re-score anyway' })
    ).toBeEnabled();
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('switches scope, and offers the selection only when there is one', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    const { onScopeChange } = render(jest.fn(), { selectedCount: 0 });

    await screen.findByText(/will be judged again/);
    expect(
      screen.getByRole('button', { name: /Selected \(0\)/ })
    ).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Everything' }));

    expect(onScopeChange).toHaveBeenCalledWith('everything');
  });

  it('says where to follow a job it has no id for', async () => {
    mockRescore.mockImplementation(async (request: { dry_run: boolean }) =>
      request.dry_run ? COUNTS : { ...COUNTS, task_id: 't-1' }
    );
    render();

    await confirm();

    expect(
      await screen.findByText(
        'The re-score started as a new run. Its progress shows on the Jobs page.'
      )
    ).toBeInTheDocument();
    expect(mockGetJob).not.toHaveBeenCalled();
  });

  it('shows why the counts could not be read', async () => {
    mockRescore.mockRejectedValue(
      new Error(
        'API error: 422 - This project has no trace metrics to re-score.'
      )
    );
    render();

    expect(
      await screen.findByText('This project has no trace metrics to re-score.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Re-score' })).toBeDisabled();
  });
});
