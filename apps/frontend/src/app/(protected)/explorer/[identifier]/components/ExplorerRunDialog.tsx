'use client';

import React, { useEffect, useId, useMemo, useState } from 'react';
import {
  Alert,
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
  MenuItem,
  Radio,
  RadioGroup,
  TextField,
  Typography,
} from '@mui/material';
import PlayArrowIcon from '@mui/icons-material/PlayArrowOutlined';
import type { TestNode, Topic } from '@/utils/api-client/interfaces/explorer';
import {
  EXPLORER_COPY,
  RUN_SCOPE,
  type RunScope,
  type RunScopeKind,
  idsInScope,
} from './explorer-tests';

const RUN_COPY = {
  TITLE: 'Run tests',
  INTRO:
    'Starts a test run of the chosen tests on the session endpoint. Each test counts as a test execution, and the run shows in Test Runs.',
  SCOPE: 'Tests to run',
  ALL: 'All tests',
  TOPIC: 'A topic',
  SELECTED: (count: number) => `The selected rows (${count})`,
  TOPIC_LABEL: 'Topic',
  SUBTOPICS: 'Include subtopics',
  ENDPOINT: (label: string) => `Endpoint: ${label}`,
  COUNT: (count: number) =>
    `${count} ${count === 1 ? 'test' : 'tests'} will run.`,
  CANCEL: 'Cancel',
  RUN: 'Run',
  STARTING: 'Starting…',
} as const;

interface ExplorerRunDialogProps {
  open: boolean;
  onClose: () => void;
  tests: TestNode[];
  topics: Topic[];
  /** The topic picked in the tree, the default scope when no rows are selected. */
  selectedTopic: string | null;
  selectedIds: string[];
  endpointLabel: string | null;
  submitting: boolean;
  onRun: (testIds: string[]) => void;
}

function defaultScope(
  selectedIds: string[],
  selectedTopic: string | null
): RunScopeKind {
  if (selectedIds.length > 0) return RUN_SCOPE.SELECTED;
  return selectedTopic ? RUN_SCOPE.TOPIC : RUN_SCOPE.ALL;
}

/** Run picks a scope (everything, a topic, the selected rows) and starts one test run. */
export default function ExplorerRunDialog({
  open,
  onClose,
  tests,
  topics,
  selectedTopic,
  selectedIds,
  endpointLabel,
  submitting,
  onRun,
}: ExplorerRunDialogProps) {
  const [kind, setKind] = useState<RunScopeKind>(RUN_SCOPE.ALL);
  const [topic, setTopic] = useState('');
  const [includeSubtopics, setIncludeSubtopics] = useState(true);
  const scopeLabelId = useId();

  useEffect(() => {
    if (!open) return;
    setKind(defaultScope(selectedIds, selectedTopic));
    setTopic(selectedTopic ?? topics[0]?.path ?? '');
    setIncludeSubtopics(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset only as the dialog opens
  }, [open]);

  const scope: RunScope = useMemo(() => {
    if (kind === RUN_SCOPE.SELECTED)
      return { kind: RUN_SCOPE.SELECTED, ids: selectedIds };
    if (kind === RUN_SCOPE.TOPIC)
      return { kind: RUN_SCOPE.TOPIC, topic, includeSubtopics };
    return { kind: RUN_SCOPE.ALL };
  }, [kind, selectedIds, topic, includeSubtopics]);
  const ids = useMemo(() => idsInScope(tests, scope), [tests, scope]);

  return (
    <Dialog
      open={open}
      onClose={submitting ? undefined : onClose}
      maxWidth="sm"
      fullWidth
    >
      <DialogTitle>{RUN_COPY.TITLE}</DialogTitle>
      <DialogContent
        sx={{ display: 'flex', flexDirection: 'column', gap: 2, pt: 1 }}
      >
        <Typography variant="body2" color="text.secondary">
          {RUN_COPY.INTRO}
        </Typography>
        {endpointLabel ? (
          <Typography variant="body2">
            {RUN_COPY.ENDPOINT(endpointLabel)}
          </Typography>
        ) : (
          <Alert severity="warning">{EXPLORER_COPY.NO_ENDPOINT}</Alert>
        )}
        <FormControl>
          <FormLabel id={scopeLabelId}>{RUN_COPY.SCOPE}</FormLabel>
          <RadioGroup
            aria-labelledby={scopeLabelId}
            value={kind}
            onChange={event => setKind(event.target.value as RunScopeKind)}
          >
            <FormControlLabel
              value={RUN_SCOPE.ALL}
              control={<Radio />}
              label={RUN_COPY.ALL}
            />
            <FormControlLabel
              value={RUN_SCOPE.TOPIC}
              control={<Radio />}
              label={RUN_COPY.TOPIC}
              disabled={topics.length === 0}
            />
            <FormControlLabel
              value={RUN_SCOPE.SELECTED}
              control={<Radio />}
              label={RUN_COPY.SELECTED(selectedIds.length)}
              disabled={selectedIds.length === 0}
            />
          </RadioGroup>
        </FormControl>
        {kind === RUN_SCOPE.TOPIC && (
          <>
            <TextField
              select
              label={RUN_COPY.TOPIC_LABEL}
              value={topic}
              onChange={event => setTopic(event.target.value)}
              fullWidth
            >
              {topics.map(t => (
                <MenuItem key={t.path} value={t.path}>
                  {t.display_path ?? t.path}
                </MenuItem>
              ))}
            </TextField>
            <FormControlLabel
              control={
                <Checkbox
                  checked={includeSubtopics}
                  onChange={event => setIncludeSubtopics(event.target.checked)}
                />
              }
              label={RUN_COPY.SUBTOPICS}
            />
          </>
        )}
        <Typography variant="body2" role="status">
          {ids.length > 0
            ? RUN_COPY.COUNT(ids.length)
            : EXPLORER_COPY.NOTHING_TO_RUN}
        </Typography>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={submitting}>
          {RUN_COPY.CANCEL}
        </Button>
        <Button
          variant="contained"
          onClick={() => onRun(ids)}
          disabled={submitting || ids.length === 0 || !endpointLabel}
          startIcon={
            submitting ? (
              <CircularProgress size={16} color="inherit" />
            ) : (
              <PlayArrowIcon />
            )
          }
        >
          {submitting ? RUN_COPY.STARTING : RUN_COPY.RUN}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
