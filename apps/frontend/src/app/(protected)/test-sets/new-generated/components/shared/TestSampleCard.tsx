'use client';

import React, { useState } from 'react';
import {
  Card,
  CardContent,
  Box,
  Paper,
  Typography,
  TextField,
  IconButton,
  Chip,
  Fade,
  Button,
  Collapse,
  Skeleton,
} from '@mui/material';
import ThumbUpIcon from '@mui/icons-material/ThumbUp';
import ThumbUpOutlinedIcon from '@mui/icons-material/ThumbUpOutlined';
import ThumbDownIcon from '@mui/icons-material/ThumbDown';
import ThumbDownOutlinedIcon from '@mui/icons-material/ThumbDownOutlined';
import SendIcon from '@mui/icons-material/Send';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import CircularProgress from '@mui/material/CircularProgress';
import type { Theme } from '@mui/material/styles';
import ConversationHistory from '@/components/common/ConversationHistory';
import { SPEC_COPY } from '@/components/tests/spec-editor/strings';
import { FACET } from '@/utils/api-client/interfaces/test-spec';
import { facetOf } from '@/utils/test-spec';
import { facetLabel } from '@/constants/test-facets';
import { TestSample } from './types';
import ContextPreview from './ContextPreview';
import { BORDER_RADIUS } from '@/styles/theme';

/** How tall a run conversation grows inside a card before it scrolls. */
const RUN_MAX_HEIGHT = 480;

const textColor = (theme: Theme) =>
  theme.palette.mode === 'dark' ? 'primary.contrastText' : 'text.primary';

interface TestSampleCardProps {
  sample: TestSample;
  onRate: (sampleId: string, rating: number) => void;
  onFeedbackChange: (sampleId: string, feedback: string) => void;
  onRegenerate?: (sampleId: string, feedback: string) => void;
  isRegenerating?: boolean;
  actionButton?: React.ReactNode;
  projectName?: string;
  projectIcon?: string;
}

function Field({ label, value }: { label: string; value?: string | null }) {
  if (!value) return null;
  return (
    <Box sx={{ mb: 1.5 }}>
      <Typography
        variant="caption"
        color="text.secondary"
        sx={{ fontWeight: 'bold', display: 'block', mb: 0.5 }}
      >
        {label}
      </Typography>
      <Typography
        variant="body2"
        sx={{ whiteSpace: 'pre-wrap', color: textColor }}
      >
        {value}
      </Typography>
    </Box>
  );
}

/** The simulation a sample asks for: its goal, then the rest on demand. */
function SimulationPlan({ sample }: { sample: TestSample }) {
  const [expanded, setExpanded] = useState(false);
  const { expect, simulation } = sample.spec;
  return (
    <Paper
      elevation={0}
      sx={{
        bgcolor: 'background.light2',
        borderRadius: BORDER_RADIUS.sm,
        px: 1.5,
        py: 1,
      }}
    >
      <Typography
        variant="caption"
        color="text.secondary"
        sx={{ fontWeight: 'bold', display: 'block', mb: 0.5 }}
      >
        {SPEC_COPY.GOAL}
      </Typography>
      <Typography
        variant="body2"
        sx={{ fontStyle: 'italic', color: textColor }}
      >
        {expect.goal}
      </Typography>
      <Button
        size="small"
        onClick={() => setExpanded(!expanded)}
        endIcon={expanded ? <ExpandLessIcon /> : <ExpandMoreIcon />}
        sx={{
          mt: 1,
          textTransform: 'none',
          fontSize: theme => theme.typography.caption.fontSize,
          color: 'text.secondary',
          p: 0,
          minWidth: 'auto',
          '&:hover': { bgcolor: 'transparent', color: 'primary.main' },
        }}
      >
        {expanded ? 'Hide details' : 'Show details'}
      </Button>
      <Collapse in={expanded}>
        <Box sx={{ mt: 1.5, pt: 1.5, borderTop: 1, borderColor: 'divider' }}>
          <Field
            label={SPEC_COPY.INSTRUCTIONS}
            value={simulation?.instructions}
          />
          <Field label={SPEC_COPY.SCENARIO} value={simulation?.scenario} />
          <Field label={SPEC_COPY.RESTRICTIONS} value={expect.restrictions} />
        </Box>
      </Collapse>
    </Paper>
  );
}

/** The turns the sample writes, each with what it expects, before it has run. */
function WrittenTurns({ sample }: { sample: TestSample }) {
  const { turns } = sample.spec;
  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
      {turns
        .map((turn, index) => ({ turn, label: SPEC_COPY.TURN(index) }))
        .map(({ turn, label }) => (
          <Box key={label}>
            {turns.length > 1 && (
              <Typography
                variant="caption"
                color="text.secondary"
                sx={{ display: 'block', mb: 0.5 }}
              >
                {label}
              </Typography>
            )}
            <Paper
              elevation={0}
              sx={{
                maxWidth: '80%',
                bgcolor: 'background.light2',
                borderRadius: BORDER_RADIUS.sm,
                px: 1.5,
                py: 1,
              }}
            >
              <Typography
                variant="body2"
                sx={{ fontStyle: 'italic', color: textColor }}
              >
                {turn.input}
              </Typography>
            </Paper>
            {turn.expect?.response && (
              <Box sx={{ display: 'flex', justifyContent: 'flex-end', mt: 1 }}>
                <Paper
                  elevation={0}
                  sx={{
                    maxWidth: '80%',
                    border: 1,
                    borderStyle: 'dashed',
                    borderColor: 'divider',
                    borderRadius: BORDER_RADIUS.sm,
                    px: 1.5,
                    py: 1,
                  }}
                >
                  <Typography
                    variant="caption"
                    color="text.secondary"
                    sx={{ fontWeight: 600, display: 'block', mb: 0.5 }}
                  >
                    {SPEC_COPY.EXPECTED_RESPONSE}
                  </Typography>
                  <Typography variant="body2">
                    {turn.expect.response}
                  </Typography>
                </Paper>
              </Box>
            )}
          </Box>
        ))}
    </Box>
  );
}

/**
 * TestSampleCard Component
 * A generated test, scripted or simulated: what it writes, and once run, the
 * conversation it had with the endpoint. Rated to steer the next generation.
 */
export default function TestSampleCard({
  sample,
  onRate,
  onFeedbackChange,
  onRegenerate,
  isRegenerating = false,
  actionButton,
  projectName,
  projectIcon,
}: TestSampleCardProps) {
  const [showFeedback, setShowFeedback] = useState(
    sample.rating === 1 || Boolean(sample.feedback)
  );
  const [localFeedback, setLocalFeedback] = useState(sample.feedback);

  const handleThumbsUp = () => {
    // Toggle: if already rated 5, set to 0 (unrated), otherwise set to 5
    const newRating = sample.rating === 5 ? 0 : 5;
    onRate(sample.id, newRating);
    setShowFeedback(false);
  };

  const handleThumbsDown = () => {
    // Toggle: if already rated 1, set to 0 (unrated), otherwise set to 1
    const newRating = sample.rating === 1 ? 0 : 1;
    onRate(sample.id, newRating);
    setShowFeedback(newRating === 1);
  };

  const handleSendFeedback = () => {
    if (localFeedback.trim() && onRegenerate) {
      onFeedbackChange(sample.id, localFeedback);
      onRegenerate(sample.id, localFeedback);
    }
  };

  const isPositive = sample.rating === 5;
  const isNegative = sample.rating === 1;
  const simulated = facetOf(sample.spec) === FACET.SIMULATED;
  const hasRun = Boolean(sample.conversation?.length);

  return (
    <Card
      elevation={0}
      sx={{
        mb: 2,
        borderRadius: BORDER_RADIUS.sm,
        border: 1,
        borderColor: 'divider',
        bgcolor: 'background.paper',
        position: 'relative',
        opacity: isRegenerating ? 0.6 : 1,
      }}
    >
      {isRegenerating && (
        <Box
          sx={{
            position: 'absolute',
            top: 0,
            left: 0,
            right: 0,
            bottom: 0,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            bgcolor: 'background.paper',
            opacity: 0.95,
            zIndex: 1,
            borderRadius: BORDER_RADIUS.sm,
          }}
        >
          <CircularProgress sx={{ mb: 1 }} />
          <Typography variant="body2" color="text.secondary">
            Regenerating sample...
          </Typography>
        </Box>
      )}
      <CardContent sx={{ p: 2, '&:last-child': { pb: 2 } }}>
        <Box sx={{ display: 'flex', gap: 1.5 }}>
          <Box sx={{ flex: 1, minWidth: 0 }}>
            <Box
              sx={{ display: 'flex', gap: 0.5, mb: 1.5, alignItems: 'center' }}
            >
              <Chip
                label={facetLabel(sample.spec)}
                size="small"
                color={simulated ? 'secondary' : 'default'}
                variant="outlined"
              />
              {sample.requirement && (
                <Chip
                  label={sample.requirement}
                  size="small"
                  color="primary"
                  variant="outlined"
                />
              )}
              {sample.topic && (
                <Chip
                  label={sample.topic}
                  size="small"
                  color="success"
                  variant="outlined"
                />
              )}
              <ContextPreview context={sample.context} />
            </Box>

            {simulated && (
              <Box sx={{ mb: sample.spec.turns.length ? 1.5 : 0 }}>
                <SimulationPlan sample={sample} />
              </Box>
            )}

            {sample.isRunning ? (
              <Box sx={{ py: 1 }}>
                <Skeleton variant="text" width="90%" />
                <Skeleton variant="text" width="60%" />
              </Box>
            ) : hasRun ? (
              <Box sx={{ mt: simulated ? 1.5 : 0 }}>
                <ConversationHistory
                  conversationSummary={sample.conversation ?? []}
                  project={{ icon: projectIcon, name: projectName }}
                  projectName={projectName}
                  density="compact"
                  disableGutters
                  maxHeight={RUN_MAX_HEIGHT}
                />
              </Box>
            ) : (
              <WrittenTurns sample={sample} />
            )}

            {sample.runError && (
              <Typography variant="body2" color="error.main" sx={{ mt: 1 }}>
                Error: {sample.runError}
              </Typography>
            )}
          </Box>

          <Box
            sx={{
              display: 'flex',
              flexDirection: 'row',
              gap: 0.5,
              alignItems: 'flex-start',
            }}
          >
            <IconButton
              aria-label="Rate as good"
              size="small"
              onClick={handleThumbsUp}
              sx={{
                color: isPositive ? 'text.primary' : 'text.disabled',
                '&:hover': { bgcolor: 'action.hover' },
              }}
            >
              {isPositive ? (
                <ThumbUpIcon fontSize="small" />
              ) : (
                <ThumbUpOutlinedIcon fontSize="small" />
              )}
            </IconButton>
            <IconButton
              aria-label="Rate as bad"
              size="small"
              onClick={handleThumbsDown}
              sx={{
                color: isNegative ? 'text.primary' : 'text.disabled',
                '&:hover': { bgcolor: 'action.hover' },
              }}
            >
              {isNegative ? (
                <ThumbDownIcon fontSize="small" />
              ) : (
                <ThumbDownOutlinedIcon fontSize="small" />
              )}
            </IconButton>
          </Box>
        </Box>

        {showFeedback && (
          <Fade in={showFeedback} timeout={300}>
            <Box sx={{ mt: 2, pt: 2, borderTop: 1, borderColor: 'divider' }}>
              <Box sx={{ display: 'flex', gap: 1, alignItems: 'flex-start' }}>
                <TextField
                  fullWidth
                  size="small"
                  placeholder="What could be improved?"
                  value={localFeedback}
                  onChange={e => setLocalFeedback(e.target.value)}
                  variant="outlined"
                  disabled={!isNegative}
                  multiline
                  maxRows={3}
                />
                <Button
                  variant="contained"
                  size="small"
                  endIcon={<SendIcon />}
                  onClick={handleSendFeedback}
                  disabled={!isNegative || !localFeedback.trim()}
                  sx={{ minWidth: theme => theme.spacing(12.5) }}
                >
                  Send
                </Button>
              </Box>
            </Box>
          </Fade>
        )}

        {actionButton && !hasRun && !sample.isRunning && (
          <Box
            sx={{
              mt: 2,
              pt: 2,
              borderTop: 1,
              borderColor: 'divider',
              display: 'flex',
              justifyContent: 'flex-end',
            }}
          >
            {actionButton}
          </Box>
        )}
      </CardContent>
    </Card>
  );
}
