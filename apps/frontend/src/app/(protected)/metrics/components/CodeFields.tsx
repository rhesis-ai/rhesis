'use client';

import * as React from 'react';
import { useMutation } from '@tanstack/react-query';
import Alert from '@mui/material/Alert';
import Box from '@mui/material/Box';
import Button from '@mui/material/Button';
import CircularProgress from '@mui/material/CircularProgress';
import Typography from '@mui/material/Typography';
import AutoFixHighIcon from '@mui/icons-material/AutoFixHigh';
import PlayArrowIcon from '@mui/icons-material/PlayArrow';
import { useAnnounce } from '@/components/common/LiveAnnouncer';
import { useActiveProject } from '@/contexts/ActiveProjectContext';
import { ApiClientFactory } from '@/utils/api-client/client-factory';
import type {
  CodeGenerateRequest,
  CodeTryRequest,
  MetricTarget,
} from '@/utils/api-client/interfaces/metric';
import { readActiveProjectId } from '@/utils/active-project';
import { codeError, STARTER_CODE } from '@/utils/code-metric';
import { getApiErrorMessage } from '@/utils/error-utils';
import CodeContract from './CodeContract';
import CodeTryPanel, { trySummary } from './CodeTryPanel';
import WriteCodeDrawer from './WriteCodeDrawer';
import PythonEditor, { type CodeProblem } from './PythonEditor';

interface CodeFieldsProps {
  code: string;
  onChange: (code: string) => void;
  /** What the code scores: Try it and Write with AI read this from recent traces. */
  target: MetricTarget;
  /** The target can't be used yet, so there is nothing to try the code on. */
  targetIncomplete?: boolean;
  showErrors?: boolean;
  /** Why the API refused to save the code. */
  saveError?: string | null;
  /** Told when the AI starts and stops writing, so the code isn't saved half way. */
  onWritingChange?: (writing: boolean) => void;
}

/** Everything about a code metric's code: write it, have it written, and try it. */
export default function CodeFields({
  code,
  onChange,
  target,
  targetIncomplete = false,
  showErrors = false,
  saveError = null,
  onWritingChange,
}: CodeFieldsProps) {
  const errorId = React.useId();
  const announce = useAnnounce();
  const { activeProject } = useActiveProject();
  const projectId = activeProject?.id
    ? String(activeProject.id)
    : readActiveProjectId();
  const [panelOpen, setPanelOpen] = React.useState(false);

  const attempt = useMutation({
    mutationFn: (request: CodeTryRequest) =>
      new ApiClientFactory().getMetricsClient().tryMetricCode(request),
    onSuccess: result => announce(trySummary(result)),
  });
  const writing = useMutation({
    mutationFn: (request: CodeGenerateRequest) =>
      new ApiClientFactory().getMetricsClient().generateMetricCode(request),
  });

  React.useEffect(() => {
    onWritingChange?.(writing.isPending);
  }, [writing.isPending, onWritingChange]);
  // Closed while writing: the code it was writing will never arrive.
  React.useEffect(() => () => onWritingChange?.(false), [onWritingChange]);

  const request = (): CodeTryRequest => ({
    project_id: projectId ?? '',
    code,
    target,
  });
  const outdated =
    !!attempt.variables &&
    JSON.stringify(attempt.variables) !== JSON.stringify(request());

  const edited = !!code.trim() && code !== STARTER_CODE;
  const write = (text: string, error?: string) => {
    writing.mutate(
      {
        project_id: projectId ?? '',
        description: text,
        target,
        ...(edited && { current_code: code }),
        ...(error && { error }),
      },
      {
        // Here, not in useMutation: it must not run once this form is closed.
        onSuccess: written => {
          onChange(written.code);
          setPanelOpen(false);
          announce(`The code is written. ${written.explanation}`);
        },
      }
    );
  };

  const writeError = writing.error
    ? getApiErrorMessage(writing.error, 'The code could not be written')
    : null;

  const problem = React.useMemo<CodeProblem | null>(() => {
    const error = attempt.data?.rows.find(row => row.error)?.error;
    return error?.line && !outdated
      ? { line: error.line, message: error.message ?? 'Error' }
      : null;
  }, [attempt.data, outdated]);

  const codeProblem = saveError ?? (showErrors ? codeError(code) : null);
  const errorRef = React.useRef<HTMLElement>(null);
  // A refused save returns here from the confirmation step; bring the reason into view.
  React.useEffect(() => {
    if (saveError) errorRef.current?.scrollIntoView?.({ block: 'center' });
  }, [saveError]);
  const blocked = !projectId
    ? 'Select a project to try the code on its traces.'
    : targetIncomplete
      ? 'Complete the target to try the code on it.'
      : null;

  return (
    <Box data-testid="code-fields">
      <CodeContract
        action={
          <Button
            type="button"
            variant="outlined"
            startIcon={
              writing.isPending ? (
                <CircularProgress size={16} />
              ) : (
                <AutoFixHighIcon />
              )
            }
            disabled={!!blocked || (writing.isPending && !panelOpen)}
            onClick={() => setPanelOpen(true)}
            sx={{ flexShrink: 0 }}
          >
            {edited ? 'Change with AI' : 'Write with AI'}
          </Button>
        }
      />
      <WriteCodeDrawer
        open={panelOpen}
        onClose={() => setPanelOpen(false)}
        edited={edited}
        writing={writing.isPending}
        error={writeError}
        onWrite={write}
      />
      {writeError && !panelOpen && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {writeError}
        </Alert>
      )}
      {writing.data && !writing.isPending && (
        <Alert severity="info" icon={<AutoFixHighIcon />} sx={{ mb: 2 }}>
          {writing.data.explanation}
        </Alert>
      )}
      <PythonEditor
        value={code}
        onChange={onChange}
        locked={writing.isPending}
        invalid={!!codeProblem}
        describedBy={codeProblem ? errorId : undefined}
        problem={problem}
      />
      {codeProblem && (
        <Typography
          ref={errorRef}
          id={errorId}
          variant="body2"
          color="error.main"
          role="alert"
          sx={{ mt: 1 }}
        >
          {codeProblem}
        </Typography>
      )}

      <Box
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 2,
          mt: 3,
        }}
      >
        <Typography variant="body2" color="text.secondary">
          {blocked ??
            'Try it runs the code on up to five recent results. Nothing is saved.'}
        </Typography>
        <Button
          type="button"
          variant="outlined"
          startIcon={
            attempt.isPending ? (
              <CircularProgress size={16} />
            ) : (
              <PlayArrowIcon />
            )
          }
          disabled={!!blocked || attempt.isPending || !!codeError(code)}
          onClick={() => attempt.mutate(request())}
          sx={{ flexShrink: 0 }}
        >
          {attempt.isPending ? 'Running...' : 'Try it'}
        </Button>
      </Box>
      {attempt.error && (
        <Alert severity="error" sx={{ mt: 2 }}>
          {getApiErrorMessage(attempt.error, 'The code could not be run')}
        </Alert>
      )}
      {attempt.data && !attempt.isPending && (
        <CodeTryPanel
          result={attempt.data}
          projectId={projectId ?? ''}
          outdated={outdated}
          onFix={
            writing.isPending
              ? undefined
              : error => write('Fix the error.', error)
          }
        />
      )}
    </Box>
  );
}
