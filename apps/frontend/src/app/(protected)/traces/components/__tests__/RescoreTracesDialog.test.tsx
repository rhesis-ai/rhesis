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
import RescoreTracesDialog from '../RescoreTracesDialog';

const mockRescore = jest.fn();
const mockGetJob = jest.fn();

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
  turns: 52,
  conversations: 6,
  metrics: [
    { id: 'm-1', name: 'Answer Relevancy' },
    { id: 'm-2', name: 'Tone' },
  ],
  job_id: null,
  task_id: null,
};

function job(overrides: Record<string, unknown>) {
  return {
    id: 'job-1',
    job_type: 'telemetry.rescore.rescore_traces',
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
      <RescoreTracesDialog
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
    request.dry_run ? COUNTS : { ...COUNTS, job_id: 'job-1', task_id: 't-1' }
  );
}

/** Confirms once the dry run's counts are shown. */
async function confirm() {
  await screen.findByText(/will be judged again/);
  fireEvent.click(screen.getByRole('button', { name: 'Re-score' }));
}

describe('RescoreTracesDialog', () => {
  it('shows the dry run counts first and changes nothing', async () => {
    mockRescore.mockResolvedValue(COUNTS);
    const { container } = render();

    expect(
      await screen.findByText(
        /40 traces \(52 turns, 6 conversations\) will be judged again with Answer Relevancy, Tone/
      )
    ).toBeInTheDocument();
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
        name: 'Re-scored 12 of 40 traces',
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

  it('says when the job finished and reads the results again', async () => {
    queuesJob();
    mockGetJob.mockResolvedValue(
      job({ status: 'completed', is_terminal: true, progress_current: 40 })
    );
    const { onFinished } = render();

    await confirm();

    expect(await screen.findByText('Re-scored 40 traces.')).toBeInTheDocument();
    await waitFor(() => expect(onFinished).toHaveBeenCalledTimes(1));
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
});
