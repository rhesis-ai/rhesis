'use client';

import * as React from 'react';
import {
  Alert,
  AlertTitle,
  Box,
  CircularProgress,
  Typography,
} from '@mui/material';
import BaseDrawer from '@/components/common/BaseDrawer';
import {
  useRescoreJob,
  useRescorePreview,
  useStartRescore,
  useStopRescore,
} from '@/hooks/useTraceRescore';
import { getApiErrorMessage } from '@/utils/error-utils';
import {
  MAX_RESCORE_TRACES,
  RESCORE_COUNT,
  type RescoreJobMetadata,
  type RescoredMetric,
  type TraceRescoreRequest,
  type TraceRescoreResponse,
} from '@/utils/api-client/interfaces/trace-rescore';
import type { Job, JobStatus } from '@/utils/api-client/interfaces/job';
import { RESCORE_TRACES_LABEL, type RescoreScopeKind } from './rescore-scope';
import RescoreScopeToggle from './RescoreScopeToggle';
import RescoreMetrics from './RescoreMetrics';
import RescoreProgress from './RescoreProgress';
import type { MetricProgress } from './rescore-strip';

const COMPLETED: JobStatus = 'completed';

interface RescoreTracesDrawerProps {
  open: boolean;
  onClose: () => void;
  /** The traces to re-score: by id, or the filters (without `dry_run`). */
  request: TraceRescoreRequest;
  /** Which of the page's filters the re-score uses, in a sentence. */
  scopeNote?: string;
  scope: RescoreScopeKind;
  onScopeChange: (kind: RescoreScopeKind) => void;
  /** Rows ticked in the list. */
  selectedCount: number;
  /** Called once the job has finished, to read the new results. */
  onFinished?: () => void;
}

const plural = (count: number, word: string) =>
  `${count} ${word}${count === 1 ? '' : 's'}`;

function Counts({ preview }: { preview: TraceRescoreResponse }) {
  const traces =
    preview.matched > preview.traces
      ? `The newest ${preview.traces} of ${plural(preview.matched, 'matching trace')}`
      : plural(preview.traces, 'trace');
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Typography variant="body1">
        {traces} ({plural(preview.turns, 'turn')},{' '}
        {plural(preview.conversations, 'conversation')}) will be judged again
        with the metrics below.
      </Typography>
      <Typography variant="body2" color="text.secondary">
        Their stored results for these metrics are replaced. Each metric is
        judged on its saved target, so change a target on the metric first.
        Reviewers&apos; verdicts stay. One re-score covers at most{' '}
        {MAX_RESCORE_TRACES} traces.
      </Typography>
    </Box>
  );
}

/** The whole project is a lot of judging to start by accident. */
function WholeProjectWarning({ preview }: { preview: TraceRescoreResponse }) {
  return (
    <Alert severity="warning">
      <AlertTitle>This covers the whole project</AlertTitle>
      {plural(preview.matched, 'trace')} match, and the newest {preview.traces}{' '}
      of them will be judged again with every metric below. Narrow it with the
      page&apos;s filters, or tick traces in the list.
    </Alert>
  );
}

function counted(job: Job, key: 'rescored' | 'failed'): number {
  const value = metadataOf(job)[key];
  return typeof value === 'number' ? value : 0;
}

/** The job's own metadata, read through the shape the backend's schema writes. */
function metadataOf(job: Job | undefined): RescoreJobMetadata {
  const raw = job?.job_metadata;
  return raw && typeof raw === 'object' ? (raw as RescoreJobMetadata) : {};
}

/**
 * The metrics a job is judging with, by the names it was queued under.
 *
 * A re-score picked up after the drawer was closed was not necessarily started with the
 * metrics the project has now, so its strips come from the job rather than the dry run.
 * The backend writes names here, never ids, which is why a name is both label and key.
 */
function metricsOf(job: Job | undefined): RescoredMetric[] | null {
  const names = metadataOf(job).metrics;
  if (!Array.isArray(names)) return null;
  return names
    .filter(name => typeof name === 'string' && name.length > 0)
    .map(name => ({ id: name, name }));
}

/** Each metric's results so far, as the job records them under its name. */
function metricCounts(job: Job | undefined): Record<string, MetricProgress> {
  const raw = metadataOf(job).metric_counts;
  if (!raw || typeof raw !== 'object') return {};
  const out: Record<string, MetricProgress> = {};
  for (const [name, value] of Object.entries(raw)) {
    if (value && typeof value === 'object') {
      out[name] = {
        name,
        passed: Number(value.passed) || 0,
        failed: Number(value.failed) || 0,
        error: Number(value.error) || 0,
        notApplicable: Number(value.not_applicable) || 0,
        noVerdict: Number(value.inconclusive) || 0,
      };
    }
  }
  return out;
}

function Finished({ job }: { job: Job }) {
  if (job.status !== COMPLETED) {
    return (
      <Alert severity="error">
        {job.error_message || 'The re-score stopped.'}
      </Alert>
    );
  }
  const rescored = counted(job, RESCORE_COUNT.RESCORED);
  const failed = counted(job, RESCORE_COUNT.FAILED);
  if (failed) {
    return (
      <Alert severity="warning">
        Re-scored {plural(rescored, 'trace')}. {plural(failed, 'trace')} could
        not be re-scored.
      </Alert>
    );
  }
  return (
    <Alert severity="success">Re-scored {plural(rescored, 'trace')}.</Alert>
  );
}

/**
 * What the chosen metrics cannot get from a stored trace, as the run preflight warns for a
 * test run. A warning, not a refusal: the person picked the metric and may know better.
 */
function MetricWarnings({ warnings }: { warnings?: string[] }) {
  if (!warnings?.length) return null;
  return (
    <Alert severity="warning">
      <AlertTitle>These metrics may not judge much here</AlertTitle>
      <Box component="ul" sx={{ m: 0, pl: 2.5 }}>
        {warnings.map(warning => (
          <li key={warning}>{warning}</li>
        ))}
      </Box>
    </Alert>
  );
}

/** The dry run's counts and metrics, then the job's strips. */
export default function RescoreTracesDrawer({
  open,
  onClose,
  request,
  scopeNote,
  scope,
  onScopeChange,
  selectedCount,
  onFinished,
}: RescoreTracesDrawerProps) {
  const [queued, setQueued] = React.useState<TraceRescoreResponse | null>(null);
  // Null until the person edits the list; until then the dry run's own metrics stand.
  const [chosen, setChosen] = React.useState<RescoredMetric[] | null>(null);
  // Once edited, the dry run is asked about the chosen metrics, so its warnings are about
  // those rather than about the project's own.
  const previewRequest = React.useMemo(
    () =>
      chosen ? { ...request, metric_ids: chosen.map(m => m.id) } : request,
    [request, chosen]
  );
  const preview = useRescorePreview(previewRequest, open && !queued);
  const start = useStartRescore();
  const stop = useStopRescore();

  // A job outlives the drawer, so a dry run that finds one reattaches to it.
  const running = preview.data?.running_job_id ?? null;
  const jobId = queued?.job_id ?? running;
  const job = useRescoreJob(jobId);
  const finished = job.data?.is_terminal ?? false;
  const watching = Boolean(jobId);

  React.useEffect(() => {
    if (finished) onFinished?.();
    // Once per finished job.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finished]);

  const metrics = chosen ?? preview.data?.metrics ?? [];

  const close = () => {
    setQueued(null);
    setChosen(null);
    start.reset();
    stop.reset();
    onClose();
  };

  const confirm = async () => {
    try {
      setQueued(
        await start.mutateAsync({
          ...request,
          metric_ids: metrics.map(m => m.id),
        })
      );
    } catch {
      // Shown from start.error.
    }
  };

  const nothing = preview.data?.traces === 0;
  const total = queued?.traces ?? preview.data?.traces ?? 0;
  const done = job.data?.progress_current ?? 0;
  // What this job is judging with, which a reattached one knows better than the dry run.
  const judging = (queued ? null : metricsOf(job.data)) ?? metrics;

  // The footer starts the re-score, then offers to stop it while it runs.
  const stoppable = watching && !finished && jobId;
  const save = stoppable
    ? () => stop.mutate(stoppable)
    : watching
      ? undefined
      : confirm;
  const nothingToStart = !preview.data || nothing || metrics.length === 0;

  return (
    <BaseDrawer
      open={open}
      onClose={close}
      title={RESCORE_TRACES_LABEL}
      closeButtonText={watching ? 'Close' : 'Cancel'}
      onSave={save}
      saveButtonText={
        watching
          ? 'Stop'
          : scope === 'everything'
            ? 'Re-score anyway'
            : 'Re-score'
      }
      loadingText={watching ? 'Stopping…' : 'Starting…'}
      loading={start.isPending || stop.isPending}
      saveDisabled={!watching && nothingToStart}
      error={
        start.error
          ? getApiErrorMessage(start.error, 'Could not start the re-score')
          : stop.error
            ? getApiErrorMessage(stop.error, 'Could not stop the re-score')
            : undefined
      }
      keepMounted={false}
    >
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {!watching && (
          <RescoreScopeToggle
            value={scope}
            onChange={onScopeChange}
            selectedCount={selectedCount}
          />
        )}
        {scopeNote && !watching && scope !== 'everything' && (
          <Typography variant="body2" color="text.secondary">
            {scopeNote}
          </Typography>
        )}
        {!watching && preview.isLoading && (
          <Box
            role="status"
            sx={{ display: 'flex', alignItems: 'center', gap: 1 }}
          >
            <CircularProgress size={20} aria-hidden />
            <Typography variant="body2">Counting the traces…</Typography>
          </Box>
        )}
        {!watching && preview.error && (
          <Alert severity="error">
            {getApiErrorMessage(preview.error, 'Could not count the traces')}
          </Alert>
        )}
        {!watching && nothing && (
          <Alert severity="info">No stored traces match.</Alert>
        )}
        {!watching && preview.data && !nothing && (
          <>
            {scope === 'everything' ? (
              <WholeProjectWarning preview={preview.data} />
            ) : (
              <Counts preview={preview.data} />
            )}
            <RescoreMetrics
              metrics={metrics}
              onAdd={metric => setChosen([...metrics, metric])}
              onRemove={id => setChosen(metrics.filter(m => m.id !== id))}
            />
            {/* Nothing chosen means nothing to warn about, whatever the project lists. */}
            {metrics.length > 0 && (
              <MetricWarnings warnings={preview.data.warnings} />
            )}
          </>
        )}
        {queued && !queued.job_id && (
          <Alert severity="info">
            The re-score started. Its progress shows on the Jobs page.
          </Alert>
        )}
        {watching && !queued && (
          <Alert severity="info">
            <AlertTitle>Already re-scoring</AlertTitle>
            This project has a re-score running. It keeps going whether this
            drawer is open or not.
          </Alert>
        )}
        {jobId && job.error && (
          <Alert severity="error">
            {getApiErrorMessage(job.error, 'Could not read the re-score job')}
          </Alert>
        )}
        {jobId && !job.error && job.data?.is_terminal && (
          <Finished job={job.data} />
        )}
        {jobId && !job.error && (
          <RescoreProgress
            total={job.data?.progress_total || total}
            done={done}
            metrics={judging}
            counts={metricCounts(job.data)}
            running={!finished}
          />
        )}
        {jobId && !job.error && !finished && (
          <Typography variant="body2" color="text.secondary">
            This runs on the worker. Closing the drawer leaves it going; come
            back here or to the Jobs page to watch it.
          </Typography>
        )}
      </Box>
    </BaseDrawer>
  );
}
