'use client';

import * as React from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  FormControlLabel,
  FormLabel,
  Radio,
  RadioGroup,
  Typography,
} from '@mui/material';
import {
  PARAMETER_VERSIONS,
  type ParameterVersions,
  type RunAgainRequest,
} from '@/utils/api-client/interfaces/test-run';
import { getApiErrorMessage } from '@/utils/error-utils';

const VERSION_LABELS: Record<ParameterVersions, string> = {
  [PARAMETER_VERSIONS.RUN]: 'The ones this run used',
  [PARAMETER_VERSIONS.CURRENT]: 'The current ones',
};

interface RunAgainDialogProps {
  open: boolean;
  onClose: () => void;
  /** What runs again, said under the title. */
  description: string;
  /** The run, or a run of the batch, took parameters from an experiment. */
  usesExperiment: boolean;
  /** Starts the run; a thrown error is shown in the dialog. */
  onRunAgain: (request: RunAgainRequest) => Promise<void>;
  /** Opens the full run settings instead, when offered. */
  onChangeSettings?: () => void;
}

/** Start a run, or a batch, again with the same settings in one step. */
export default function RunAgainDialog({
  open,
  onClose,
  description,
  usesExperiment,
  onRunAgain,
  onChangeSettings,
}: RunAgainDialogProps) {
  const titleId = React.useId();
  const descriptionId = React.useId();
  const [failuresOnly, setFailuresOnly] = React.useState(false);
  const [versions, setVersions] = React.useState<ParameterVersions>(
    PARAMETER_VERSIONS.RUN
  );
  const [running, setRunning] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!open) return;
    setFailuresOnly(false);
    setVersions(PARAMETER_VERSIONS.RUN);
    setError(null);
  }, [open]);

  const runAgain = async () => {
    setRunning(true);
    setError(null);
    try {
      await onRunAgain({
        failures_only: failuresOnly,
        ...(usesExperiment && { parameter_versions: versions }),
      });
      onClose();
    } catch (err) {
      setError(getApiErrorMessage(err, 'Could not start the run.'));
    } finally {
      setRunning(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={running ? undefined : onClose}
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      maxWidth="sm"
      fullWidth
    >
      <DialogTitle id={titleId} sx={{ typography: 'h5' }}>
        Run again
      </DialogTitle>
      <DialogContent>
        <Typography id={descriptionId} sx={{ mb: 2 }}>
          {description}
        </Typography>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <FormControlLabel
            control={
              <Checkbox
                checked={failuresOnly}
                onChange={event => setFailuresOnly(event.target.checked)}
                disabled={running}
              />
            }
            label="Only failed and errored tests"
          />
          {usesExperiment && (
            <FormControl disabled={running}>
              <FormLabel id={`${titleId}-versions`}>
                Parameter versions
              </FormLabel>
              <RadioGroup
                aria-labelledby={`${titleId}-versions`}
                value={versions}
                onChange={event =>
                  setVersions(event.target.value as ParameterVersions)
                }
              >
                {Object.values(PARAMETER_VERSIONS).map(value => (
                  <FormControlLabel
                    key={value}
                    value={value}
                    control={<Radio />}
                    label={VERSION_LABELS[value]}
                  />
                ))}
              </RadioGroup>
            </FormControl>
          )}
          {error && (
            <Alert severity="error" role="alert">
              {error}
            </Alert>
          )}
        </Box>
      </DialogContent>
      <DialogActions>
        {onChangeSettings && (
          <Button
            onClick={onChangeSettings}
            disabled={running}
            sx={{ mr: 'auto' }}
          >
            Change settings
          </Button>
        )}
        <Button onClick={onClose} disabled={running}>
          Cancel
        </Button>
        <Button
          variant="contained"
          onClick={() => void runAgain()}
          disabled={running}
          startIcon={
            running ? <CircularProgress size={16} color="inherit" /> : null
          }
        >
          Run again
        </Button>
      </DialogActions>
    </Dialog>
  );
}
