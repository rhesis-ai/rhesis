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

jest.mock('@/utils/api-client/client-factory', () => ({
  ApiClientFactory: jest.fn().mockImplementation(() => ({
    getTelemetryClient: () => ({ rescoreTraces: mockRescore }),
    getJobsClient: () => ({ getJob: mockGetJob }),
  })),
}));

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

function render(onFinished = jest.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = baseRender(
    <QueryClientProvider client={client}>
      <RescoreTracesDrawer
        open
        onClose={jest.fn()}
        request={REQUEST}
        scopeNote="Uses the project, environment and time range filters."
        onFinished={onFinished}
      />
    </QueryClientProvider>
  );
  return { ...view, onFinished };
}

beforeEach(() => {
  mockRescore.mockReset();
  mockGetJob.mockReset();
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
  it('shows the dry run counts first and changes nothing', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    const { container } = render();

    expect(
      await screen.findByText(
        /40 traces \(52 messages, 6 conversations\) will be judged again with the metrics chosen below/
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole('checkbox', { name: 'Answer Relevancy' })
    ).toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Tone' })).toBeChecked();
    expect(mockRescore).toHaveBeenCalledTimes(1);
    expect(mockRescore).toHaveBeenCalledWith({ ...REQUEST, dry_run: true });
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('then queues the job and shows its progress', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(job({}));
    const { container } = render();

    await confirm();

    expect(
      await screen.findByRole('progressbar', {
        name: 'Judged 12 of 40 traces',
      })
    ).toBeInTheDocument();
    expect(mockRescore).toHaveBeenLastCalledWith({
      ...REQUEST,
      dry_run: false,
    });
    expect(mockGetJob).toHaveBeenCalledWith('job-1');
    expect(screen.queryByRole('button', { name: 'Re-score' })).toBeNull();
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });

  it('re-scores only the metrics left chosen', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(job({}));
    const { container } = render();

    fireEvent.click(await screen.findByRole('checkbox', { name: 'Tone' }));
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
        evaluation_model_id: 'model-judge',
        dry_run: false,
      })
    );
  });

  it('needs at least one metric', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    render();

    fireEvent.click(
      await screen.findByRole('checkbox', { name: 'Answer Relevancy' })
    );
    fireEvent.click(screen.getByRole('checkbox', { name: 'Tone' }));

    expect(screen.getByRole('button', { name: 'Re-score' })).toBeDisabled();
  });

  it('says when the job finished, links its run and reads the results again', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({ status: 'completed', is_terminal: true, progress_current: 40 })
    );
    const { onFinished, container } = render();

    await confirm();

    expect(
      await screen.findByText('The re-score finished.')
    ).toBeInTheDocument();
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
    mockRescore.mockResolvedValue({ ...COUNTS, metrics: [] });
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    baseRender(
      <QueryClientProvider client={client}>
        <RescoreTracesDrawer
          open
          onClose={jest.fn()}
          request={{ project_id: 'p-1', test_run_id: 'run-1' }}
        />
      </QueryClientProvider>
    );

    expect(
      await screen.findByText(
        /This test run's 40 results .* by the metrics that judge its tests/
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.getByRole('button', { name: 'Re-score' })).toBeEnabled();
  });

  it('counts down from the request before the job starts', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({ status: 'queued', progress_current: null, progress_total: null })
    );
    render();

    await confirm();

    expect(
      await screen.findByRole('progressbar', { name: 'Judged 0 of 40 traces' })
    ).toBeInTheDocument();
  });

  it('shows an error reading the job', async () => {
    queuesJob();
    mockGetJob.mockRejectedValue(
      new Error('API error: 500 - Job lookup failed')
    );
    render();

    await confirm();

    expect(await screen.findByText('Job lookup failed')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).toBeNull();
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

  it('shows a re-score already running (409) and stays on the counts', async () => {
    const running =
      'This project is already re-scoring traces. Wait for that job to finish.';
    mockRescore.mockImplementation(async (request: { dry_run: boolean }) => {
      if (request.dry_run) return COUNTS;
      throw new Error(`API error: 409 - ${running}`);
    });
    const { container } = render();

    await confirm();

    expect(await screen.findByText(running)).toBeInTheDocument();
    expect(screen.getByText(/will be judged again/)).toBeInTheDocument();
    expect(await axe(container.ownerDocument.body)).toHaveNoViolations();
  });
});
