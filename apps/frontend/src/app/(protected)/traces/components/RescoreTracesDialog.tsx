'use client';

import * as React from 'react';
import NextLink from 'next/link';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  FormGroup,
  FormLabel,
  Checkbox,
  LinearProgress,
  Link,
  Typography,
} from '@mui/material';
import {
  useRescoreJob,
  useRescorePreview,
  useStartRescore,
} from '@/hooks/useTraceRescore';
import ModelSelector from '@/components/common/ModelSelector';
import { getApiErrorMessage } from '@/utils/error-utils';
import {
  MAX_RESCORE_TRACES,
  type RescoredMetric,
  type TraceRescoreRequest,
  type TraceRescoreResponse,
} from '@/utils/api-client/interfaces/trace-rescore';
import type { Job, JobStatus } from '@/utils/api-client/interfaces/job';
import { RESCORE_TRACES_LABEL } from './rescore-scope';

const TITLE_ID = 'rescore-traces-title';
const JUDGE_LABEL = 'Evaluation Model';
const COMPLETED: JobStatus = 'completed';

interface RescoreTracesDialogProps {
  open: boolean;
  onClose: () => void;
  /** The traces to re-score: by id, or the filters (without `dry_run`). */
  request: TraceRescoreRequest;
  /** Which of the page's filters the re-score uses, in a sentence. */
  scopeNote?: string;
  /** Called once the job has finished, to read the new results. */
  onFinished?: () => void;
}

const plural = (count: number, word: string) =>
  `${count} ${word}${count === 1 ? '' : 's'}`;

function Counts({
  preview,
  ofTestRun,
}: {
  preview: TraceRescoreResponse;
  ofTestRun: boolean;
}) {
  const traces = ofTestRun
    ? `This test run's ${plural(preview.traces, 'result')}`
    : preview.matched > preview.traces
      ? `The newest ${preview.traces} of ${plural(preview.matched, 'matching trace')}`
      : plural(preview.traces, 'trace');
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Typography variant="body1">
        {traces} ({plural(preview.turns, 'turn')},{' '}
        {plural(preview.conversations, 'conversation')}) will be judged again
        {ofTestRun
          ? ' by the metrics that judge its tests.'
          : ' with the metrics chosen below.'}
      </Typography>
      <Typography variant="body2" color="text.secondary">
        The re-score is a new run, so the stored results stay to compare with,
        and reviewers&apos; verdicts carry over to the new results.
        {!ofTestRun &&
          ` Each metric is judged on its saved target, so change a target on the metric first. One re-score covers at most ${MAX_RESCORE_TRACES} traces.`}
      </Typography>
    </Box>
  );
}

function RunLink({ testRunId }: { testRunId: string | null }) {
  if (!testRunId) return null;
  return (
    <Link component={NextLink} href={`/test-runs/${testRunId}`}>
      Open the re-score run
    </Link>
  );
}

function Finished({ job }: { job: Job }) {
  if (job.status !== COMPLETED) {
    return (
      <Alert severity="error">
        {job.error_message || 'The re-score stopped.'}
      </Alert>
    );
  }
  return <Alert severity="success">The re-score finished.</Alert>;
}

function Progress({ job, queued }: { job: Job | undefined; queued: number }) {
  if (job?.is_terminal) return <Finished job={job} />;
  const done = job?.progress_current ?? 0;
  // Until the job starts it has no total; the request's count stands in.
  const total = job?.progress_total || queued;
  const label = `Judged ${done} of ${plural(total, 'trace')}`;
  return (
    <Box
      role="status"
      sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
    >
      <Typography variant="body2">{label}</Typography>
      <LinearProgress
        variant="determinate"
        value={total ? (done / total) * 100 : 0}
        aria-label={label}
      />
    </Box>
  );
}

/** The project's trace metrics to judge again, every one chosen to start with. */
function MetricChoice({
  metrics,
  chosen,
  onToggle,
}: {
  metrics: RescoredMetric[];
  chosen: Set<string>;
  onToggle: (id: string) => void;
}) {
  return (
    <Box component="fieldset" sx={{ border: 0, m: 0, p: 0 }}>
      <FormLabel component="legend">Metrics</FormLabel>
      <FormGroup>
        {metrics.map(metric => (
          <FormControlLabel
            key={metric.id}
            control={
              <Checkbox
                checked={chosen.has(metric.id)}
                onChange={() => onToggle(metric.id)}
              />
            }
            label={metric.name}
          />
        ))}
      </FormGroup>
    </Box>
  );
}

/** Two steps: the dry run's counts, then the job's progress. */
export default function RescoreTracesDialog({
  open,
  onClose,
  request,
  scopeNote,
  onFinished,
}: RescoreTracesDialogProps) {
  const [queued, setQueued] = React.useState<TraceRescoreResponse | null>(null);
  // Ids left out of the re-score; every metric the dry run lists is in by default.
  const [skipped, setSkipped] = React.useState<Set<string>>(new Set());
  // Empty is the default model: the project's evaluation model judges.
  const [judgeId, setJudgeId] = React.useState('');
  const preview = useRescorePreview(request, open && !queued);
  const start = useStartRescore();
  const job = useRescoreJob(queued?.job_id ?? null);
  const finished = job.data?.is_terminal ?? false;

  React.useEffect(() => {
    if (finished) onFinished?.();
    // Once per finished job.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finished]);

  const metrics = preview.data?.metrics ?? [];
  const chosen = new Set(
    metrics.filter(m => !skipped.has(m.id)).map(m => m.id)
  );
  const toggle = (id: string) =>
    setSkipped(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const close = () => {
    setQueued(null);
    setSkipped(new Set());
    setJudgeId('');
    start.reset();
    onClose();
  };

  const confirm = async () => {
    try {
      // Every metric chosen is the default, which judges every project trace metric.
      const metricIds = skipped.size > 0 ? [...chosen] : request.metric_ids;
      setQueued(
        await start.mutateAsync({
          ...request,
          metric_ids: metricIds,
          evaluation_model_id: judgeId || undefined,
        })
      );
    } catch {
      // Shown from start.error.
    }
  };

  const nothing = preview.data?.traces === 0;
  // A test run's re-score is judged by its tests' own metrics, so there is no choice.
  const ofTestRun = Boolean(request.test_run_id);

  return (
    <Dialog
      open={open}
      onClose={close}
      fullWidth
      maxWidth="sm"
      aria-labelledby={TITLE_ID}
    >
      <DialogTitle id={TITLE_ID}>{RESCORE_TRACES_LABEL}</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {scopeNote && !queued && (
          <Typography variant="body2" color="text.secondary">
            {scopeNote}
          </Typography>
        )}
        {!queued && preview.isLoading && (
          <Box
            role="status"
            sx={{ display: 'flex', alignItems: 'center', gap: 1 }}
          >
            <CircularProgress size={20} aria-hidden />
            <Typography variant="body2">Counting the traces…</Typography>
          </Box>
        )}
        {!queued && preview.error && (
          <Alert severity="error">
            {getApiErrorMessage(preview.error, 'Could not count the traces')}
          </Alert>
        )}
        {!queued && nothing && (
          <Alert severity="info">No stored traces match.</Alert>
        )}
        {!queued && preview.data && !nothing && (
          <>
            <Counts preview={preview.data} ofTestRun={ofTestRun} />
            {!ofTestRun && (
              <MetricChoice
                metrics={metrics}
                chosen={chosen}
                onToggle={toggle}
              />
            )}
            <ModelSelector
              value={judgeId}
              onChange={setJudgeId}
              label={JUDGE_LABEL}
              purpose="evaluation"
              compact
              enabled={open}
            />
          </>
        )}
        {start.error && (
          <Alert severity="error">
            {getApiErrorMessage(start.error, 'Could not start the re-score')}
          </Alert>
        )}
        {queued && !queued.job_id && (
          <Alert severity="info">
            The re-score started as a new run. Its progress shows on the Jobs
            page.
          </Alert>
        )}
        {queued?.job_id && job.error && (
          <Alert severity="error">
            {getApiErrorMessage(job.error, 'Could not read the re-score job')}
          </Alert>
        )}
        {queued?.job_id && !job.error && (
          <Progress job={job.data} queued={queued.traces} />
        )}
        {queued && <RunLink testRunId={queued.test_run_id} />}
      </DialogContent>
      <DialogActions>
        <Button onClick={close}>{queued ? 'Close' : 'Cancel'}</Button>
        {!queued && (
          <Button
            variant="contained"
            onClick={confirm}
            disabled={
              !preview.data ||
              nothing ||
              (!ofTestRun && chosen.size === 0) ||
              start.isPending
            }
          >
            Re-score
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
