'use client';

import * as React from 'react';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Typography,
} from '@mui/material';
import {
  useRescoreJob,
  useRescorePreview,
  useStartRescore,
} from '@/hooks/useTraceRescore';
import { getApiErrorMessage } from '@/utils/error-utils';
import {
  MAX_RESCORE_TRACES,
  type TraceRescoreRequest,
  type TraceRescoreResponse,
} from '@/utils/api-client/interfaces/trace-rescore';
import type { Job, JobStatus } from '@/utils/api-client/interfaces/job';

export const RESCORE_TRACES_LABEL = 'Re-score traces';
const TITLE_ID = 'rescore-traces-title';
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

function Counts({ preview }: { preview: TraceRescoreResponse }) {
  const names = preview.metrics.map(m => m.name).join(', ');
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      <Typography variant="body1">
        {plural(preview.traces, 'trace')} ({plural(preview.turns, 'turn')},{' '}
        {plural(preview.conversations, 'conversation')}) will be judged again
        with {names}.
      </Typography>
      <Typography variant="body2" color="text.secondary">
        Their stored results for these metrics are replaced. Each metric is
        judged on its saved target, so change a target on the metric first.
        Reviewers&apos; verdicts stay. At most {MAX_RESCORE_TRACES} traces,
        newest first.
      </Typography>
    </Box>
  );
}

function Progress({ job }: { job: Job | undefined }) {
  const total = job?.progress_total ?? 0;
  const done = job?.progress_current ?? 0;
  const label = `Re-scored ${done} of ${plural(total, 'trace')}`;
  if (job?.is_terminal) {
    return job.status === COMPLETED ? (
      <Alert severity="success">Re-scored {plural(done, 'trace')}.</Alert>
    ) : (
      <Alert severity="error">
        {job.error_message || 'The re-score stopped.'}
      </Alert>
    );
  }
  return (
    <Box
      role="status"
      sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}
    >
      <Typography variant="body2">{label}</Typography>
      <LinearProgress
        variant={total ? 'determinate' : 'indeterminate'}
        value={total ? (done / total) * 100 : undefined}
        aria-label={label}
      />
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
  const [jobId, setJobId] = React.useState<string | null>(null);
  const preview = useRescorePreview(request, open && !jobId);
  const start = useStartRescore();
  const job = useRescoreJob(jobId);
  const finished = job.data?.is_terminal ?? false;

  React.useEffect(() => {
    if (finished) onFinished?.();
    // Once per finished job.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finished]);

  const close = () => {
    setJobId(null);
    start.reset();
    onClose();
  };

  const confirm = async () => {
    try {
      const queued = await start.mutateAsync(request);
      setJobId(queued.job_id);
    } catch {
      // Shown from start.error.
    }
  };

  const nothing = preview.data?.traces === 0;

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
        {scopeNote && !jobId && (
          <Typography variant="body2" color="text.secondary">
            {scopeNote}
          </Typography>
        )}
        {!jobId && preview.isLoading && (
          <Box
            role="status"
            sx={{ display: 'flex', alignItems: 'center', gap: 1 }}
          >
            <CircularProgress size={20} aria-hidden />
            <Typography variant="body2">Counting the traces…</Typography>
          </Box>
        )}
        {!jobId && preview.error && (
          <Alert severity="error">
            {getApiErrorMessage(preview.error, 'Could not count the traces')}
          </Alert>
        )}
        {!jobId && nothing && (
          <Alert severity="info">No stored traces match.</Alert>
        )}
        {!jobId && preview.data && !nothing && (
          <Counts preview={preview.data} />
        )}
        {start.error && (
          <Alert severity="error">
            {getApiErrorMessage(start.error, 'Could not start the re-score')}
          </Alert>
        )}
        {jobId && <Progress job={job.data} />}
      </DialogContent>
      <DialogActions>
        <Button onClick={close}>{jobId ? 'Close' : 'Cancel'}</Button>
        {!jobId && (
          <Button
            variant="contained"
            onClick={confirm}
            disabled={!preview.data || nothing || start.isPending}
          >
            Re-score
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
