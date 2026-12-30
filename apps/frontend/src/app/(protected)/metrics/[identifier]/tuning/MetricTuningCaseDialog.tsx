'use client';

import React, { useEffect, useId, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  IconButton,
  Paper,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import BaseDrawer from '@/components/common/BaseDrawer';
import { sectionEditButtonSx } from '@/components/common/SectionCardActions';
import { BORDER_RADIUS, rem } from '@/styles/theme-constants';
import type {
  MetricTuningCase,
  MetricTuningCaseCreate,
  MetricTuningCaseTurn,
} from '@/utils/api-client/interfaces/metric-tuning';

export interface MetricTuningCaseDialogProps {
  open: boolean;
  onClose: () => void;
  /** Present when editing; absent when adding. */
  tuningCase?: MetricTuningCase | null;
  /** Whether this metric judges against a reference answer, so one is asked for. */
  groundTruthRequired?: boolean;
  /** Whether this metric reads the goal, so one is asked for. */
  readsGoal?: boolean;
  /** What the metric asks for that a case can't give, as people read it. */
  cannotGive?: string[];
  onSubmit: (data: MetricTuningCaseCreate) => Promise<void>;
}

interface TurnDraft extends MetricTuningCaseTurn {
  key: number;
}

const filled = (turn: MetricTuningCaseTurn) =>
  turn.input.trim().length > 0 && turn.reply.trim().length > 0;

/**
 * Add or edit one tuning case.
 *
 * A case is a conversation whose last reply is the answer the metric judges,
 * with no verdict. What the metric should have said is not written down in
 * advance; a reviewer judges what it actually said after a run.
 */
export default function MetricTuningCaseDialog({
  open,
  onClose,
  tuningCase,
  groundTruthRequired = false,
  readsGoal = false,
  cannotGive = [],
  onSubmit,
}: MetricTuningCaseDialogProps) {
  const idPrefix = useId();
  const [earlier, setEarlier] = useState<TurnDraft[]>([]);
  const [judged, setJudged] = useState<MetricTuningCaseTurn>({
    input: '',
    reply: '',
  });
  const [nextKey, setNextKey] = useState(0);
  const [referenceAnswer, setReferenceAnswer] = useState('');
  const [goal, setGoal] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  // Reset the form whenever the drawer opens, so a previous edit does not leak
  // into the next add.
  useEffect(() => {
    if (!open) return;
    const turns = tuningCase?.turns ?? [];
    setEarlier(turns.slice(0, -1).map((turn, key) => ({ ...turn, key })));
    setJudged(turns[turns.length - 1] ?? { input: '', reply: '' });
    setNextKey(turns.length);
    setReferenceAnswer(tuningCase?.reference_answer ?? '');
    setGoal(tuningCase?.goal ?? '');
    setError('');
  }, [open, tuningCase]);

  // Every turn is what the metric is run over, so a case with a blank one
  // cannot be run at all.
  const complete = filled(judged) && earlier.every(filled);

  const addEarlier = () => {
    setEarlier([...earlier, { key: nextKey, input: '', reply: '' }]);
    setNextKey(nextKey + 1);
  };

  const updateEarlier = (key: number, change: Partial<MetricTuningCaseTurn>) =>
    setEarlier(earlier.map(t => (t.key === key ? { ...t, ...change } : t)));

  const handleSave = async () => {
    if (!complete) {
      setError('Every message needs an input and a reply.');
      return;
    }
    setSaving(true);
    setError('');
    try {
      await onSubmit({
        turns: [...earlier, judged].map(({ input, reply }) => ({
          input: input.trim(),
          reply: reply.trim(),
        })),
        // Sent even when blank: on an update an omitted field means "leave the
        // stored one alone", and this form submits every field, so an emptied
        // one has to say so rather than say nothing.
        reference_answer: referenceAnswer.trim(),
        ...(readsGoal ? { goal: goal.trim() } : {}),
      });
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to save the case.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <BaseDrawer
      open={open}
      onClose={onClose}
      title={tuningCase ? 'Edit tuning case' : 'Add tuning case'}
      onSave={handleSave}
      loading={saving}
      saveDisabled={!complete}
      error={error}
      saveButtonText={tuningCase ? 'Save' : 'Add case'}
    >
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
        <Typography variant="body2" color="text.secondary">
          A case is a conversation, and this metric judges its last answer. Run
          the metric over it, then say whether what it came back with was right.
        </Typography>

        {cannotGive.length > 0 && (
          <Alert severity="info">
            This metric asks for {cannotGive.join(' and ')}, which a tuning case
            can’t give yet. Its cases come back as not applicable.
          </Alert>
        )}

        {earlier.map((turn, index) => {
          const headingId = `${idPrefix}-turn-${turn.key}`;
          const name = `Message ${index + 1}`;
          return (
            <Paper
              key={turn.key}
              component="section"
              variant="outlined"
              aria-labelledby={headingId}
              sx={{
                p: 2,
                borderRadius: BORDER_RADIUS.md,
                display: 'flex',
                flexDirection: 'column',
                gap: 2,
              }}
            >
              <Box sx={{ display: 'flex', alignItems: 'center' }}>
                <Typography id={headingId} variant="subtitle2" sx={{ flex: 1 }}>
                  {name}
                </Typography>
                <Tooltip title="Remove message">
                  <IconButton
                    aria-label={`Remove message: ${name}`}
                    onClick={() =>
                      setEarlier(earlier.filter(t => t.key !== turn.key))
                    }
                  >
                    <DeleteOutlineIcon />
                  </IconButton>
                </Tooltip>
              </Box>
              <TextField
                label="Input"
                value={turn.input}
                onChange={e =>
                  updateEarlier(turn.key, { input: e.target.value })
                }
                required
                fullWidth
                multiline
              />
              <TextField
                label="Reply"
                value={turn.reply}
                onChange={e =>
                  updateEarlier(turn.key, { reply: e.target.value })
                }
                required
                fullWidth
                multiline
              />
            </Paper>
          );
        })}

        <Box>
          <Button
            size="small"
            variant="outlined"
            sx={sectionEditButtonSx}
            startIcon={<AddIcon sx={{ fontSize: rem(20) }} />}
            onClick={addEarlier}
          >
            Add an earlier message
          </Button>
        </Box>

        <TextField
          label="Input"
          value={judged.input}
          onChange={e => setJudged({ ...judged, input: e.target.value })}
          required
          fullWidth
          multiline
          minRows={2}
          placeholder="How are you?"
          helperText={
            earlier.length
              ? 'What was asked last.'
              : 'What was asked of the system under test.'
          }
        />

        <TextField
          label="Output"
          value={judged.reply}
          onChange={e => setJudged({ ...judged, reply: e.target.value })}
          required
          fullWidth
          multiline
          minRows={3}
          placeholder="I am fine, thanks for asking."
          helperText="The answer this metric has to judge."
        />

        {groundTruthRequired && (
          <TextField
            label="Reference answer"
            value={referenceAnswer}
            onChange={e => setReferenceAnswer(e.target.value)}
            fullWidth
            multiline
            minRows={2}
            placeholder="I am fine, thanks for asking."
            helperText="What the system under test should have answered. This metric judges against it."
          />
        )}

        {readsGoal && (
          <TextField
            label="Goal"
            value={goal}
            onChange={e => setGoal(e.target.value)}
            fullWidth
            multiline
            minRows={2}
            placeholder="Order a sofa at the best available price."
            helperText="What the conversation was for. This metric reads it."
          />
        )}
      </Box>
    </BaseDrawer>
  );
}
